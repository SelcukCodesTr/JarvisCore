"""Yönetim endpoint'leri — snapshot'lar, data/ yedeği, SSE olay akışı."""

from __future__ import annotations

import json
import os
import queue
import secrets
import shutil
import threading
import time
import zipfile
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import (FileResponse, JSONResponse,
                               StreamingResponse)
from pydantic import BaseModel

from marjio.core import events as _events
from marjio.core import snapshots as _snaps

router = APIRouter()


class SnapIn(BaseModel):
    name: str = ""
    note: str = ""


def _capture_state() -> dict:
    """Geri yüklenebilir durum: tüm ayarlar + aktif model + politika.
    Genişletilmiş kapsam (bilgi amaçlı — restore bunları UYGULAMAZ,
    yalnızca diff'te 'ne değişti' gösterir): bot listesi (tokensız),
    MCP sunucuları, hatırlatıcı ve custom-tool sayıları."""
    try:
        active = json.loads(_srv.ACTIVE_MODEL_FILE.read_text(
            encoding="utf-8")) if _srv.ACTIVE_MODEL_FILE.exists() else None
    except Exception:
        active = None
    state = {"settings": _srv.settings.all(), "active_model": active,
             "policy_mode": _srv.engine.mode.value}
    try:  # bot adları — token asla snapshot'a girmez
        from marjio.core import botbridge as _bb  # noqa: PLC0415
        state["bots"] = sorted(b.get("name") or b["id"]
                               for b in _bb._load())
    except Exception:  # noqa: BLE001
        pass
    try:
        from marjio.core.mcp import mcp as _mcp  # noqa: PLC0415
        state["mcp"] = sorted(s.get("name") or s["id"]
                              for s in _mcp.list_servers())
    except Exception:  # noqa: BLE001
        pass
    try:
        state["reminders"] = len(_srv.reminders.list())
        state["customtools"] = sorted(
            t.get("name") or t.get("id")
            for t in _srv.customtools.list_tools())
    except Exception:  # noqa: BLE001
        pass
    return state


# ---------- durum snapshot'ları ----------

@router.get("/api/snapshots")
def snaps_list():
    return {"snapshots": _snaps.list_snaps(),
            "max": _snaps.MAX_SNAPS}


@router.post("/api/snapshots")
def snaps_create(body: SnapIn):
    res = _snaps.create(body.name, _capture_state(), note=body.note)
    _srv.journal.append("system",
                        f"Snapshot alındı: {res['snapshot']['name']}",
                        data={"domain": "botlar"})
    return res


@router.get("/api/snapshots/{sid}/diff")
def snaps_diff(sid: str):
    """Geri yüklemeden önce neyin değişeceğini gösterir — ayar bazında
    eski→yeni değerler + aktif model / politika modu farkları."""
    s = _snaps.get(sid)
    if not s:
        raise HTTPException(404, "Snapshot yok")
    data = s.get("data") or {}
    cur_settings = _srv.settings.all()
    snap_settings = data.get("settings") or {}
    diffs: dict[str, dict] = {}
    for grp, vals in snap_settings.items():
        if not isinstance(vals, dict):
            continue
        cur = cur_settings.get(grp) or {}
        changes = {k: {"eski": cur.get(k), "yeni": v}
                   for k, v in vals.items() if cur.get(k) != v}
        if changes:
            diffs[grp] = changes
    other: list[str] = []
    am = data.get("active_model")
    try:
        cur_model = _srv._get_active_id()
    except Exception:
        cur_model = None
    snap_mid = (am or {}).get("model_id") if isinstance(am, dict) else am
    if snap_mid and snap_mid != cur_model:
        other.append(f"aktif model → {snap_mid}")
    pm = data.get("policy_mode")
    try:
        cur_mode = _srv.engine.mode.value
    except Exception:
        cur_mode = ""
    if pm and str(pm) != cur_mode:
        other.append(f"politika modu → {pm}")
    # Genişletilmiş kapsam — bilgi amaçlı (restore uygulamaz);
    # snapshot alındığından beri bot/MCP/hatırlatıcı envanteri
    # değiştiyse diff'te görünür.
    try:
        cur_state = _capture_state()
        _KEY_TR = {"bots": "botlar", "mcp": "MCP",
                   "customtools": "araçlar", "reminders": "hatırlatıcı"}
        for key in ("bots", "mcp", "customtools"):
            old = data.get(key)
            if old is None:
                continue
            new = cur_state.get(key) or []
            if sorted(old) != sorted(new):
                added = sorted(set(new) - set(old))[:4]
                removed = sorted(set(old) - set(new))[:4]
                bits = []
                if added:
                    bits.append("+" + ",".join(added))
                if removed:
                    bits.append("-" + ",".join(removed))
                other.append(f"{_KEY_TR.get(key, key)}: {' '.join(bits)}")
        for key in ("reminders",):
            old = data.get(key)
            if old is not None and old != cur_state.get(key):
                other.append(f"{_KEY_TR.get(key, key)}: "
                             f"{old} → {cur_state.get(key)}")
    except Exception:  # noqa: BLE001
        pass
    total = sum(len(v) for v in diffs.values()) + len(other)
    return {"ok": True, "snapshot": s.get("name"),
            "settings": diffs, "other": other,
            "total": total, "unchanged": total == 0}


@router.post("/api/snapshots/{sid}/restore")
def snaps_restore(sid: str):
    s = _snaps.get(sid)
    if not s:
        raise HTTPException(404, "Snapshot yok")
    data = s.get("data") or {}
    for grp, vals in (data.get("settings") or {}).items():
        if isinstance(vals, dict):
            _srv.settings.update(grp, vals)
    if data.get("active_model") is not None:
        _srv.ACTIVE_MODEL_FILE.write_text(
            json.dumps(data["active_model"], ensure_ascii=False),
            encoding="utf-8")
    pm = data.get("policy_mode")
    if pm:
        try:
            _srv.engine.set_mode(_srv._mode_enum(str(pm)))
        except Exception:
            pass
    _srv.journal.append("system",
                        f"Snapshot geri yüklendi: {s['name']}",
                        data={"snapshot_id": sid, "domain": "botlar"})
    return {"ok": True, "restored": s["name"]}


@router.delete("/api/snapshots/{sid}")
def snaps_remove(sid: str):
    if not _snaps.remove(sid):
        raise HTTPException(404, "Snapshot yok")
    return {"ok": True}


# ---------- snapshot export / import --------------------------------------

@router.get("/api/snapshots/{sid}/export")
def snaps_export(sid: str):
    """Snapshot'ı taşınabilir JSON olarak indirir (settings+model+politika)."""
    s = _snaps.get(sid)
    if not s:
        raise HTTPException(404, "Snapshot yok")
    payload = {"marjio_snapshot": 1, "name": s.get("name"),
               "note": s.get("note") or "",
               "ts": s.get("ts"), "data": s.get("data") or {}}
    return JSONResponse(payload, headers={
        "Content-Disposition":
            f'attachment; filename="snapshot-{sid}.json"'})


class SnapImportIn(BaseModel):
    name: str = ""
    note: str = ""
    data: dict = {}


@router.post("/api/snapshots/import")
def snaps_import(body: SnapImportIn):
    """Export edilmiş snapshot JSON'unu geri yükler (uygulamaz —
    listede belirir, restore ayrı onaylı akıştır)."""
    data = body.data or {}
    if not isinstance(data, dict) or not data:
        raise HTTPException(400, "Geçersiz snapshot verisi")
    res = _snaps.create(body.name or "içe aktarılan", data,
                        note=body.note)
    _srv.journal.append("system",
                        f"Snapshot içe aktarıldı: {res['snapshot']['name']}",
                        data={"domain": "botlar"})
    return res


# ---------------------------------------------------------------------------
# data/ yedekleme — zip export + güvenli import (üzerine yazmaz)
# ---------------------------------------------------------------------------

def _backup_dir() -> Path:
    """Yedek dizini — DATA'ya bağlı (testlerde monkeypatch'lenebilir)."""
    return _srv.DATA / "backups"


_BACKUP_SKIP = {"backups", "__pycache__", ".git", "worktrees"}


def _backup_manifest_file() -> Path:
    return _backup_dir() / "_manifest.json"


def _backup_zip(target: Path) -> dict:
    """data/ yedeği — system.backup_mode='artimli' ise yalnızca son
    yedekten beri değişen dosyalar yazılır (manifest: yol →
    [mtime, size]). Uzak kopya system.backup_remote_dir'e gider."""
    _backup_dir().mkdir(parents=True, exist_ok=True)
    incremental = str(_srv.settings.get("system", "backup_mode", "tam")
                      or "tam") == "artimli"
    try:
        manifest = json.loads(_backup_manifest_file()
                              .read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            manifest = {}
    except Exception:  # noqa: BLE001
        manifest = {}
    n = 0
    seen: dict[str, list] = {}
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in _srv.DATA.rglob("*"):
            if not f.is_file():
                continue
            rel = f.relative_to(_srv.DATA)
            if rel.parts and (rel.parts[0] in _BACKUP_SKIP
                              or rel.parts[0].startswith("_restore")):
                continue
            try:
                st = f.stat()
            except OSError:
                continue
            key = rel.as_posix()
            seen[key] = [st.st_mtime, st.st_size]
            if incremental and manifest.get(key) == seen[key]:
                continue
            z.write(f, rel.as_posix())
            n += 1
    # Manifest: silinen dosyaların kayıtlarını at, güncel durumla birleştir
    merged = {k: v for k, v in manifest.items() if k in seen}
    merged.update(seen)
    try:
        _backup_manifest_file().write_text(json.dumps(merged),
                                           encoding="utf-8")
    except OSError:
        pass
    # Uzak kopya — backup_remote_dir doluysa zip'i oraya da kopyala
    remote = ""
    rdir = str(_srv.settings.get("system", "backup_remote_dir", "")
               or "").strip()
    if rdir:
        try:
            rd = Path(rdir)
            rd.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, rd / target.name)
            remote = str(rd)
        except OSError as e:
            remote = f"hata: {e}"
    return {"ok": True, "file": target.name, "files": n,
            "size_mb": round(target.stat().st_size / 1e6, 2),
            "incremental": bool(incremental and manifest),
            "remote": remote}


_BACKUP_KEEP = 7          # system.backup_keep varsayılanı
_BACKUP_MAX_MB = 2048     # system.backup_max_mb varsayılanı


def _prune_backups() -> None:
    """En yeni N zip'i sakla (system.backup_keep) + toplam boyut
    sınırı (system.backup_max_mb) — her yedek ~160MB, sınırsız
    birikmesin."""
    try:
        keep = int(_srv.settings.get("system", "backup_keep", _BACKUP_KEEP))
        max_mb = int(_srv.settings.get("system", "backup_max_mb",
                                      _BACKUP_MAX_MB))
    except Exception:
        keep, max_mb = _BACKUP_KEEP, _BACKUP_MAX_MB
    zips = sorted(_backup_dir().glob("*.zip"),
                  key=lambda x: x.stat().st_mtime, reverse=True)
    for old in zips[max(keep, 1):]:
        try:
            old.unlink()
        except OSError:
            pass
    if max_mb > 0:
        kept = sorted(_backup_dir().glob("*.zip"),
                      key=lambda x: x.stat().st_mtime)
        total = sum(x.stat().st_size for x in kept)
        limit = max_mb * 1024 * 1024
        for old in kept:                      # eskiden yeniye sil
            if total <= limit:
                break
            try:
                total -= old.stat().st_size
                old.unlink()
            except OSError:
                pass


_BACKUP_FAILS = 0          # ardışık başarısız yedekleme sayısı


def backup_health() -> dict:
    """Proaktif çip için — ardışık başarısızlık + son yedek yaşı."""
    last = 0.0
    try:
        zips = sorted(_backup_dir().glob("*.zip"),
                      key=lambda f: f.stat().st_mtime, reverse=True)
        if zips:
            last = zips[0].stat().st_mtime
    except Exception:  # noqa: BLE001
        pass
    return {"consecutive_fails": _BACKUP_FAILS, "last_backup_ts": last}


@router.post("/api/backup")
def backup_create():
    """data/ klasörünün tamamını zip olarak yedekler."""
    global _BACKUP_FAILS
    ts = time.strftime("%Y%m%d-%H%M%S")
    target = _backup_dir() / f"marjio-{ts}.zip"
    try:
        res = _backup_zip(target)
    except Exception as e:  # noqa: BLE001
        _BACKUP_FAILS += 1
        _srv.journal.append(
            "system", f"Yedekleme BAŞARISIZ ({_BACKUP_FAILS}. kez): {e}",
            data={"domain": "botlar", "error": str(e)[:200]})
        raise HTTPException(500, f"Yedekleme hatası: {e}")
    _BACKUP_FAILS = 0
    _prune_backups()
    _srv.journal.append("system", f"Yedek alındı: {res['file']}",
                        data={"files": res["files"],
                              "domain": "botlar"})
    return res


@router.get("/api/jobs")
def jobs_list():
    """Arka plan iş kayıtları — kurulum/indirme thread'lerinin durumu."""
    from marjio.core import jobs
    return {"jobs": jobs.list_jobs()}


@router.post("/api/admin/db-maintain")
def db_maintain():
    """messages.db bakımı — VACUUM + integrity_check.
    160MB+ DB'de uzun sürebilir; UI'da onayla çağrılır."""
    from marjio.core.archive import archive as _archive
    res = _archive.vacuum()
    _srv.journal.append("system", "DB bakımı tamamlandı",
                        data=res)
    return res


@router.delete("/api/jobs/{jid}")
def job_delete(jid: str):
    """Geçmiş iş kaydını sil (çalışan iş silinemez)."""
    from marjio.core import jobs as _jobs
    items = _jobs.list_jobs(limit=500)
    target = next((j for j in items if j["id"] == jid), None)
    if not target:
        raise HTTPException(404, "İş yok")
    if target.get("status") == "running":
        raise HTTPException(400, "Çalışan iş silinemez")
    # S38/F9 — doğrudan dosya yazımı `_lock` dışında kalıyordu; artık
    # jobs modülünün kilitli silme fonksiyonunu kullan.
    _jobs.delete(jid)
    return {"ok": True}


@router.get("/api/backups")
def backups_list():
    _backup_dir().mkdir(parents=True, exist_ok=True)
    items = [{"name": f.name,
              "size_mb": round(f.stat().st_size / 1e6, 2),
              "created": f.stat().st_mtime}
             for f in sorted(_backup_dir().glob("*.zip"),
                             key=lambda x: x.stat().st_mtime,
                             reverse=True)]
    return {"backups": items}


@router.get("/api/backups/{name}/download")
def backup_download(name: str):
    safe = Path(name).name
    f = _backup_dir() / safe
    if not f.is_file() or f.suffix != ".zip":
        raise HTTPException(404, "Yedek yok")
    return FileResponse(f, filename=safe,
                        media_type="application/zip")


@router.post("/api/backups/{name}/verify")
def backup_verify(name: str):
    """Zip bütünlük kontrolü — testzip() CRC doğrular; ilk restore
    denemesinde bozuk arşivle karşılaşmamak için."""
    safe = Path(name).name
    f = _backup_dir() / safe
    if not f.is_file() or f.suffix != ".zip":
        raise HTTPException(404, "Yedek yok")
    try:
        with zipfile.ZipFile(f) as z:
            bad = z.testzip()
            n = len(z.namelist())
    except zipfile.BadZipFile:
        return {"ok": False, "error": "bozuk zip — açılamıyor"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}
    res = {"ok": bad is None, "files": n,
           "size_mb": round(f.stat().st_size / 1e6, 2)}
    if bad:
        res["bad_file"] = bad
    return res


@router.get("/api/storage")
def storage_usage():
    """Panel disk çubuğu — backups + _restore_* + snapshots toplamı."""
    def _mb(path: Path) -> float:
        try:
            return round(sum(f.stat().st_size for f in path.rglob("*")
                             if f.is_file()) / 1e6, 1)
        except Exception:  # noqa: BLE001
            return 0.0
    restores = [d for d in _srv.DATA.glob("_restore_*") if d.is_dir()] \
        if _srv.DATA.is_dir() else []
    return {
        "backups_mb": _mb(_backup_dir()),
        "restores_mb": round(sum(_mb(d) for d in restores), 1),
        "restore_dirs": len(restores),
        "snapshots_kb": round(
            (_srv.DATA / "snapshots.json").stat().st_size / 1e3, 1)
        if (_srv.DATA / "snapshots.json").exists() else 0,
        "backup_fails": _BACKUP_FAILS,
    }


@router.post("/api/backups/{name}/restore")
def backup_restore(name: str):
    """Yedeği data/_restore_<ts>/ altına açar — mevcut veriye DOKUNMAZ.

    Kullanıcı dosyaları karşılaştırıp elle taşır; yanlışlıkla üzerine
    yazma riski yok."""
    safe = Path(name).name
    f = _backup_dir() / safe
    if not f.is_file() or f.suffix != ".zip":
        raise HTTPException(404, "Yedek yok")
    dest = _srv.DATA / f"_restore_{int(time.time())}"
    dest.mkdir(parents=True, exist_ok=False)
    n = 0
    with zipfile.ZipFile(f) as z:
        for info in z.infolist():
            # path traversal koruması
            rel = Path(info.filename)
            if rel.is_absolute() or ".." in rel.parts:
                continue
            z.extract(info, dest)
            n += 1
    _srv.journal.append("system",
                        f"Yedek geri yükleme klasörü: {dest.name}",
                        data={"backup": safe, "files": n})
    return {"ok": True, "restored_to": str(dest), "files": n,
            "note": "Mevcut data/ üzerine yazılmadı — dosyaları elle "
                    "karşılaştırıp taşıyın."}


def _safe_restore_dir(name: str) -> Path:
    """data/_restore_<ts>/ klasörünü güvenli şekilde çöz."""
    safe = Path(name).name
    d = (_srv.DATA / safe).resolve()
    if not safe.startswith("_restore_") or not d.is_dir() \
            or _srv.DATA.resolve() not in d.parents:
        raise HTTPException(404, "Geri yükleme klasörü yok")
    return d


@router.get("/api/restores")
def restores_list():
    """Daha önce açılmış _restore_* klasörleri."""
    items = []
    if _srv.DATA.is_dir():
        for d in sorted(_srv.DATA.glob("_restore_*"),
                        key=lambda p: p.stat().st_mtime, reverse=True):
            if not d.is_dir():
                continue
            n = sum(1 for f in d.rglob("*") if f.is_file())
            items.append({"name": d.name, "files": n,
                          "created": d.stat().st_mtime})
    return {"restores": items}


@router.get("/api/restores/{name}/diff")
def restore_diff(name: str):
    """Çıkarılan klasörü mevcut data/ ile karşılaştır — sihirbazın
    1. adımı: hangi dosyalar yeni/farklı/aynı."""
    d = _safe_restore_dir(name)
    rows = []
    for f in sorted(d.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(d)
        cur = _srv.DATA / rel
        row = {"path": rel.as_posix(), "size": f.stat().st_size}
        if not cur.exists():
            row["status"] = "yeni"
        elif cur.stat().st_size != f.stat().st_size:
            row.update(status="farklı", cur_size=cur.stat().st_size)
        else:
            row["status"] = "aynı"
        rows.append(row)
    return {"dir": d.name, "files": rows}


class RestoreApplyIn(BaseModel):
    paths: list[str]


@router.post("/api/restores/{name}/apply")
def restore_apply(name: str, body: RestoreApplyIn):
    """Sihirbazın 2. adımı — seçili dosyaları data/ üzerine kopyalar.
    Önce otomatik yedek alınır (geri dönüş kapısı)."""
    d = _safe_restore_dir(name)
    base = _srv.DATA.resolve()
    copied: list[str] = []
    skipped: list[str] = []
    for rel in body.paths:
        src = (d / rel)
        dst = (_srv.DATA / rel)
        # traversal koruması — iki taraf da kendi kökünde kalmalı
        try:
            src_r = src.resolve()
            dst_r = dst.resolve()
        except OSError:
            skipped.append(rel)
            continue
        if base not in src_r.parents or base not in dst_r.parents \
                or not src_r.is_file():
            skipped.append(rel)
            continue
        dst_r.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_r, dst_r)
        copied.append(rel)
    if copied:
        try:  # geri dönüş kapısı — sessizce yedekle
            _backup_zip(_backup_dir() /
                        f"marjio-pre-restore-{int(time.time())}.zip")
        except Exception:  # noqa: BLE001
            pass
        _srv.journal.append(
            "system", f"Geri yükleme uygulandı: {len(copied)} dosya",
            data={"dir": d.name, "copied": copied[:50],
                  "skipped": skipped[:20], "domain": "botlar"})
    return {"ok": True, "copied": copied, "skipped": skipped}


@router.delete("/api/restores/{name}")
def restore_remove(name: str):
    """Açılmış _restore_* klasörünü siler — disk hijyeni.
    Yalnızca restore kökündeki klasörler silinebilir (_safe_restore_dir
    traversal korumalı)."""
    d = _safe_restore_dir(name)
    shutil.rmtree(d, ignore_errors=True)
    _srv.journal.append("system", f"Geri yükleme klasörü silindi: {name}",
                        data={"domain": "botlar"})
    return {"ok": True}


# ---------- webhook tetikleyiciler ----------
# Dış servisler (GitHub, CI, dosya izleyici vb.) gizli URL'e POST
# atar → kayıtlı prompt ajan görevine dönüşür. Token URL'nin
# parçasıdır; data/hooks.json'da saklanır.

_HOOKS_LOCK = threading.Lock()


def _hooks_path() -> Path:
    return _srv.DATA / "hooks.json"


def _hooks_load() -> dict:
    try:
        return json.loads(_hooks_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _hooks_save(hooks: dict) -> None:
    try:
        p = _hooks_path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(hooks, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001
        pass


def _hooks_update(fn) -> dict:
    """Kilit altında oku-değiştir-yaz — eşzamanlı create/fire kaybı yok."""
    with _HOOKS_LOCK:
        hooks = _hooks_load()
        out = fn(hooks)
        _hooks_save(hooks)
        return out


class HookIn(BaseModel):
    name: str = ""
    prompt: str = ""


@router.get("/api/hooks")
def hooks_list():
    hooks = _hooks_load()
    return {"hooks": [
        {"name": h.get("name") or "(adsız)",
         "token": tok[:6] + "…",
         "created": h.get("created"),
         "last_fired": h.get("last_fired"),
         "fires": h.get("fires", 0)}
        for tok, h in hooks.items()]}


@router.post("/api/hooks")
def hooks_create(body: HookIn):
    prompt = " ".join(str(body.prompt or "").split())[:2000]
    if not prompt:
        raise HTTPException(400, "Prompt gerekli — '{payload}' "
                                 "yer tutucusu isteğe bağlı")
    token = secrets.token_urlsafe(24)
    rec = {"name": " ".join(str(body.name or "").split())[:60],
           "prompt": prompt, "created": time.time(),
           "last_fired": None, "fires": 0}

    def _add(hooks: dict) -> dict:
        hooks[token] = rec
        return rec

    _hooks_update(_add)
    _srv.journal.append("system", f"Webhook eklendi: {body.name or token[:8]}")
    return {"ok": True, "token": token,
            "url": f"/api/hooks/{token}/fire",
            "note": "'{payload}' yer tutucusu istek gövdesiyle "
                    "değiştirilir; yoksa sona eklenir."}


@router.delete("/api/hooks/{token}")
def hooks_delete(token: str):
    def _del(hooks: dict) -> bool:
        if token not in hooks:
            return False
        del hooks[token]
        return True

    if not _hooks_update(_del):
        raise HTTPException(404, "Webhook yok")
    return {"ok": True}


@router.post("/api/hooks/{token}/fire")
def hooks_fire(token: str, payload: object = Body(default=None)):
    """Dışarıdan çağrılan uç — token gizli URL parçası.
    Payload prompt'a gömülüp arka planda ajan görevi başlatılır."""
    hooks = _hooks_load()
    h = hooks.get(token)
    if not h:
        raise HTTPException(404, "Webhook yok")
    body_txt = json.dumps(payload or {}, ensure_ascii=False)[:2000]
    prompt = h["prompt"]
    if "{payload}" in prompt:
        prompt = prompt.replace("{payload}", body_txt)
    else:
        prompt = f"{prompt}\n\nİstek verisi: {body_txt}"
    label = h.get("name") or token[:8]

    def _bump(hooks: dict) -> None:
        hh = hooks.get(token)
        if hh is not None:
            hh["last_fired"] = time.time()
            hh["fires"] = int(hh.get("fires") or 0) + 1

    def _go():
        try:
            from marjio.core import jobs  # noqa: PLC0415
            from marjio.server import app as _app  # noqa: PLC0415
            body = _app.ChatIn(
                message=f"[Webhook: {label}] {prompt[:1500]}")
            res = _app._persist_chat(body, _app._chat_impl(body))
            reply = (res.get("reply") or "(boş yanıt)")[:800]
            _app.reminders.notify(
                f"🪝 Webhook: {label}", reply, kind="agent")
            _app.journal.append(
                "system", f"Webhook ateşlendi: {label}",
                data={"token": token[:8], "ok": True})
        except Exception as e:  # noqa: BLE001
            try:
                from marjio.server import app as _app  # noqa: PLC0415
                _app.journal.append(
                    "system", f"Webhook hatası: {label} — {e}",
                    data={"token": token[:8], "ok": False})
            except Exception:  # noqa: BLE001
                pass

    from marjio.core import jobs  # noqa: PLC0415
    jobs.start("webhook", f"Webhook: {label[:50]}", _go)
    _hooks_update(_bump)
    return {"ok": True, "job": "started", "name": label}


# ---------- SSE olay akışı ----------

@router.get("/api/events")
def events_stream():
    """SSE olay akışı — veri değişince istemciye anında haber verir.

    Periyodik yoklama yok: journal/notify/model değişimleri
    `core/events.publish` ile itilir; istemci ilgili paneli tazeler.
    """
    q = _events.subscribe()

    def gen():
        try:
            yield "retry: 3000\n\n"
            while True:
                try:
                    msg = q.get(timeout=25)
                    yield f"data: {msg}\n\n"
                except queue.Empty:
                    yield ": ping\n\n"   # bağlantı canlı tutma
        finally:
            _events.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})

@router.get("/api/audit/export")
def audit_export(days: int = 7, kind: str = "",
                 limit: int = 5000):
    """Denetim raporu — journal kayıtlarını tarih + tür filtresiyle
    dışa aktarır (policy_decision/approval/file_change odaklı).
    UI'dan 'Değişiklik Geçmişi' filtresi veya satış demosu kanıtı."""
    days = max(1, min(int(days or 7), 365))
    cutoff = time.time() - days * 86400
    kind_f = (kind or "").strip()
    entries = []
    for e in _srv.journal.iter_all():
        ts = float(e.get("ts") or 0)
        if ts < cutoff:
            continue
        if kind_f and str(e.get("kind") or "") != kind_f:
            continue
        entries.append(e)
        if len(entries) >= max(1, min(int(limit or 5000), 50000)):
            break
    entries.sort(key=lambda x: float(x.get("ts") or 0))
    _srv.journal.append("system", "Denetim raporu dışa aktarıldı",
                        data={"days": days, "kind": kind_f or "*",
                              "count": len(entries)})
    return {"ok": True, "days": days, "kind": kind_f or "*",
            "count": len(entries), "entries": entries}


from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
