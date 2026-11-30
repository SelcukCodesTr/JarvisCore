"""Arayüz endpoint'leri — sohbet oturumları + sürüm/restart."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from marjio import __version__ as APP_VERSION

router = APIRouter()


@router.get("/")
def index():
    # no-cache: WebView2 eski index.html'i cache'lemesin.
    return FileResponse(_srv.WEB / "index.html",
                        headers={"Cache-Control": "no-cache"})


@router.get("/m")
def mobile():
    """Hafif mobil arayüz — telefondan minimal sohbet."""
    return FileResponse(_srv.WEB / "mobile.html",
                        headers={"Cache-Control": "no-cache"})


@router.get("/manifest.webmanifest")
def pwa_manifest():
    return FileResponse(_srv.WEB / "manifest.webmanifest",
                        media_type="application/manifest+json",
                        headers={"Cache-Control": "no-cache"})


@router.get("/sw.js")
def pwa_sw():
    # Kök scope için SW kökte servis edilmeli.
    return FileResponse(_srv.WEB / "sw.js",
                        media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@router.get("/icons/{name}")
def pwa_icon(name: str):
    p = _srv.WEB / "icons" / name
    if not p.is_file() or p.suffix != ".png":
        raise HTTPException(404, "İkon yok")
    return FileResponse(p, media_type="image/png")


# --- Sohbet oturumları -------------------------------------------------------

class ConversationIn(BaseModel):
    title: str = ""
    project_id: str | None = None


@router.get("/api/conversations")
def conv_list():
    return {"items": _srv.conversations.list()}


@router.post("/api/conversations")
def conv_create(body: ConversationIn):
    c = _srv.conversations.create(body.title, body.project_id)
    return {"ok": True, "conversation": c}


@router.get("/api/conversations-export")
def conv_export():
    """Tüm sohbetleri JSON olarak dışa aktarır (yedek)."""
    return {"items": _srv.conversations.all_raw(),
            "exported_at": time.time()}


class ConvImportIn(BaseModel):
    items: list = []


@router.post("/api/conversations-import")
def conv_import(body: ConvImportIn):
    """Dışa aktarılmış sohbetleri yeni id'lerle içe aktarır."""
    n = _srv.conversations.import_items(body.items)
    _srv.journal.append("system", f"Sohbet içe aktarımı: {n} konuşma")
    return {"ok": True, "imported": n}


@router.post("/api/conversations/digest-backfill")
def conv_digest_backfill():
    """Mevcut sohbet arşivinin digest'lerini geriye dönük üretir —
    convrecall backfill; ref determinizmi sayesinde tekrar
    çağrıda upsert olur (güvenle tekrar çalıştırılabilir)."""
    try:
        from marjio.core import convrecall as _cr  # noqa: PLC0415
        out = _cr.backfill(_srv.conversations)
        _srv.journal.append(
            "system",
            f"Sohbet digest backfill: {out['digests']} özet / "
            f"{out['convs']} konuşma")
        return {"ok": True, **out}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"Backfill başarısız: {e}")


@router.get("/api/conversations/{cid}")
def conv_get(cid: str):
    c = _srv.conversations.get(cid)
    if not c:
        raise HTTPException(404, "Sohbet bulunamadı")
    return c


@router.get("/api/conversations/{cid}/messages")
def conv_messages(cid: str, before: float | None = None,
                  limit: int = 50):
    """Sayfalı mesaj geçmişi — `before` ile eskiye doğru sayfalar."""
    c = _srv.conversations.get(cid)
    if not c:
        raise HTTPException(404, "Sohbet bulunamadı")
    # idx = ham listedeki mutlak konum — sayfalama penceresi kaysa bile
    # PATCH/branch doğru mesaja gider (DOM sırası değil).
    msgs = [(i, m) for i, m in enumerate(c.get("messages", []))
            if m.get("role") in ("user", "assistant")]
    if before is not None:
        msgs = [(i, m) for i, m in msgs if m.get("ts", 0) < before]
    has_more = len(msgs) > limit
    return {"items": [{**m, "idx": i} for i, m in msgs[-limit:]],
            "has_more": has_more}


@router.patch("/api/conversations/{cid}")
def conv_rename(cid: str, body: ConversationIn):
    if not _srv.conversations.rename(cid, body.title):
        raise HTTPException(404, "Sohbet bulunamadı")
    return {"ok": True}


class PinIn(BaseModel):
    text: str = ""
    on: bool = True


@router.post("/api/conversations/{cid}/pins")
def conv_pin(cid: str, body: PinIn):
    """Mesaj sabitleme — metin-bazlı, tarayıcılar arası senkron."""
    if not _srv.conversations.get(cid):
        raise HTTPException(404, "Sohbet bulunamadı")
    pins = _srv.conversations.set_pin(cid, body.text, body.on)
    if pins is None:
        raise HTTPException(404, "Sohbet bulunamadı")
    return {"ok": True, "pins": pins}


class TruncIn(BaseModel):
    upto: int = 0   # bu indeks dahil kalır, sonrası silinir


@router.post("/api/conversations/{cid}/truncate")
def conv_truncate(cid: str, body: TruncIn):
    """Konuşmayı bir noktada keser — 'yeniden üret' akışı.
    Arşiv (SQLite) append-only günlüktür; oradaki kayıtlar kalır,
    konuşma listesi kaynağı kısalır."""
    if not _srv.conversations.get(cid):
        raise HTTPException(404, "Sohbet bulunamadı")
    # Kırpılacak mesajların ts'leri — vektör anıları bunlarla eşleşir
    _c = _srv.conversations.get(cid) or {}
    _msgs = _c.get("messages") or []
    _upto = max(0, min(int(body.upto), len(_msgs) - 1)) \
        if _msgs else 0
    _dead_ts = {m.get("ts") for m in _msgs[_upto + 1:]
                if m.get("ts")}
    removed = _srv.conversations.truncate(cid, body.upto)
    if removed is None:
        raise HTTPException(404, "Sohbet bulunamadı")
    if _dead_ts:
        try:
            from marjio.core import vectormem as _vm  # noqa: PLC0415
            _vm.delete_conv_ts(cid, _dead_ts)
        except Exception:  # noqa: BLE001
            pass
    _srv.journal.append("system",
                        f"Sohbet kırpıldı: {removed} mesaj silindi")
    return {"ok": True, "removed": removed}


class BranchIn(BaseModel):
    up_to: int = 0   # bu indeks dahil önceki mesajlar yeni sohbete kopyalanır


@router.post("/api/conversations/{cid}/branch")
def conv_branch(cid: str, body: BranchIn):
    """Sohbeti bir noktadan dallandırır: ilk N mesajı yeni sohbete kopyalar."""
    if body.up_to < 1:
        raise HTTPException(400, "up_to >= 1 olmalı")
    nc = _srv.conversations.branch(cid, body.up_to - 1)
    if not nc:
        raise HTTPException(404, "Sohbet bulunamadı")
    return {"ok": True, "conversation": nc}


@router.delete("/api/conversations/{cid}")
def conv_delete(cid: str):
    if not _srv.conversations.delete(cid):
        raise HTTPException(404, "Sohbet bulunamadı")
    # Vektör indeksindeki 'chat:<cid>:*' anıları da temizle —
    # yoksa silinen sohbetin mesajları "geçen sefer" hatırlamasıyla
    # geri döner (yetim anı sorunu).
    try:
        from marjio.core import vectormem as _vm  # noqa: PLC0415
        _vm.delete_chat(cid)
    except Exception:  # noqa: BLE001 — temizlik opsiyonel
        pass
    # Proje hafızasındaki conv:<cid> etiketli sohbet notlarını da sil
    try:
        _srv.memory.forget_by_tag(f"conv:{cid}")
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True}


class MsgEditIn(BaseModel):
    content: str


@router.patch("/api/conversations/{cid}/messages/{idx}")
def conv_edit_message(cid: str, idx: int, body: MsgEditIn):
    """Mesaj içeriğini yerinde günceller (kullanıcı mesajı düzeltmesi)."""
    if not _srv.conversations.get(cid):
        raise HTTPException(404, "Sohbet bulunamadı")
    if not _srv.conversations.update_message(cid, idx,
                                             body.content[:20000]):
        raise HTTPException(404, "Mesaj bulunamadı")
    return {"ok": True}


@router.delete("/api/conversations/{cid}/messages/{idx}")
def conv_delete_message(cid: str, idx: int):
    """Tek mesajı siler — ara mesajlarda sonraki bağlam etkilenebilir."""
    _c = _srv.conversations.get(cid)
    if not _c:
        raise HTTPException(404, "Sohbet bulunamadı")
    _msgs = _c.get("messages") or []
    _ts = (_msgs[idx].get("ts")
           if 0 <= idx < len(_msgs) else None)
    if not _srv.conversations.delete_message(cid, idx):
        raise HTTPException(404, "Mesaj bulunamadı")
    # Vektör anısı: mesajın ait olduğu user+assistant çiftini ts ile sil
    if _ts:
        try:
            from marjio.core import vectormem as _vm  # noqa: PLC0415
            _vm.delete_conv_ts(cid, {_ts})
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True}


# --- Sürüm / canlı güncelleme -----------------------------------------------

_BUILD_CACHE = {"ui": "", "code": "", "ts": 0.0}


def _hash_paths(paths) -> str:
    import hashlib
    h = hashlib.sha1()
    for f in sorted(paths):
        try:
            st = f.stat()
            h.update(f"{f.name}:{st.st_mtime_ns}".encode())
        except OSError:
            pass
    return h.hexdigest()[:12]


def _build_id() -> dict[str, str]:
    """Kaynak parmak izleri — ui (arayüz) ve code (backend) ayrı."""
    now = time.time()
    if now - _BUILD_CACHE["ts"] < 10:
        return {"ui": _BUILD_CACHE["ui"], "code": _BUILD_CACHE["code"]}
    src = list((_srv.ROOT / "src").rglob("*.py"))
    ui_files = [_srv.WEB / "index.html",
                *(_srv.WEB / "js").glob("*.js")] if (_srv.WEB / "js").exists() \
        else [_srv.WEB / "index.html"]
    _BUILD_CACHE["ui"] = _hash_paths(ui_files)
    _BUILD_CACHE["code"] = _hash_paths(src)
    _BUILD_CACHE["ts"] = now
    return {"ui": _BUILD_CACHE["ui"], "code": _BUILD_CACHE["code"]}


@router.get("/api/version")
def version():
    """Q1 — tek kaynaktan sürüm + build/UI parmak izi."""
    b = _build_id()
    return {"version": APP_VERSION, "build": b["code"], "ui": b["ui"],
            "api_version": 2}


@router.post("/api/system/restart")
def system_restart():
    """Uygulamayı güncellemek için yeniden başlatır."""
    _srv.journal.append("system", "Uygulama yeniden başlatma istendi",
                        data={"build": _build_id()["code"]})
    helper = _srv.ROOT / "tools" / "restart_app.py"
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    subprocess.Popen(
        [sys.executable, str(helper), str(os.getpid())],
        cwd=str(_srv.ROOT), env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL)
    return {"ok": True, "restarting": True,
            "note": "Uygulama birkaç saniye içinde yeniden başlayacak."}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
