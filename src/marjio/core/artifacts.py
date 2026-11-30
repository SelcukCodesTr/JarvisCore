"""Artifact deposu — sohbette üretilen kalıcı eserler (Claude
Artifacts karşılığı).

Her eser `data/artifacts/<id>/` altında yaşar:

    meta.json      → {id,title,kind,created_ts,updated_ts,
                     conversation_id,project_id,current,
                     versions:[{v,ts,note,size}]}
    content.<ext>  → güncel içerik
    versions/v<N>.<ext> → sürüm anlık görüntüleri (son 10 saklanır)

Türler (kind): markdown, html, code, text, slides. İçerik düz metindir —
politika kapısından geçmez çünkü uygulama içi veri alanıdır
(data/); yine de araç katmanı WRITE_LOCAL gate'inden geçirir.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
ROOT = DATA / "artifacts"
MAX_CONTENT = 400_000          # ~400KB — SSE/UI taşınabilir sınır
MAX_VERSIONS = 10

KINDS = {
    "markdown": (".md", "text/markdown"),
    "html": (".html", "text/html"),
    "code": (".txt", "text/plain"),
    "text": (".txt", "text/plain"),
    "slides": (".json", "application/json"),
}
_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def _dir(aid: str) -> Path | None:
    d = (ROOT / aid).resolve()
    if ROOT.resolve() not in d.parents:
        return None
    return d if d.is_dir() else None


def _ext(kind: str) -> str:
    return KINDS.get(kind, KINDS["text"])[0]


def _read_meta(d: Path) -> dict[str, Any] | None:
    try:
        return json.loads((d / "meta.json").read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_meta(d: Path, meta: dict[str, Any]) -> None:
    (d / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def _content_path(d: Path, meta: dict[str, Any]) -> Path:
    return d / f"content{_ext(meta.get('kind') or 'text')}"


def _snapshot(d: Path, meta: dict[str, Any], note: str = "") -> None:
    """Güncel içeriği versions/v<N>.<ext> olarak saklar."""
    vers = meta.setdefault("versions", [])
    v = int(meta.get("current") or len(vers) or 0) + 1
    try:
        vd = d / "versions"
        vd.mkdir(exist_ok=True)
        src = _content_path(d, meta)
        if src.is_file():
            (vd / f"v{v}{_ext(meta.get('kind') or 'text')}").write_bytes(
                src.read_bytes())
        vers.append({"v": v, "ts": time.time(), "note": note[:200],
                     "size": src.stat().st_size if src.is_file() else 0})
        meta["current"] = v
        # eski sürümleri buda
        while len(vers) > MAX_VERSIONS:
            old = vers.pop(0)
            try:
                (d / "versions" / f"v{old['v']}{_ext(meta.get('kind') or 'text')}"
                 ).unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass


def _public(meta: dict[str, Any], d: Path | None = None) -> dict[str, Any]:
    out = {k: meta.get(k) for k in
           ("id", "title", "kind", "created_ts", "updated_ts",
            "conversation_id", "project_id", "current")}
    out["versions"] = len(meta.get("versions") or [])
    if d is not None:
        try:
            out["size"] = _content_path(d, meta).stat().st_size
        except OSError:
            out["size"] = 0
    return out


def create(title: str, kind: str, content: str, *,
           conversation_id: str = "", project_id: str = "",
           note: str = "") -> dict[str, Any]:
    """Yeni eser oluşturur; ilk sürüm v1 olarak saklanır."""
    kind = kind if kind in KINDS else "text"
    content = str(content or "")[:MAX_CONTENT]
    aid = uuid.uuid4().hex[:10]
    while (ROOT / aid).exists():
        aid = uuid.uuid4().hex[:10]
    d = ROOT / aid
    d.mkdir(parents=True, exist_ok=True)
    meta = {"id": aid, "title": str(title or "eser")[:200],
            "kind": kind, "created_ts": time.time(),
            "updated_ts": time.time(),
            "conversation_id": str(conversation_id or "")[:80],
            "project_id": str(project_id or "")[:80],
            "current": 0, "versions": []}
    _content_path(d, meta).write_text(content, encoding="utf-8")
    _snapshot(d, meta, note or "oluşturuldu")
    meta["updated_ts"] = time.time()
    _write_meta(d, meta)
    return {"ok": True, "artifact": _public(meta, d),
            "id": aid}


def update(aid: str, *, content: str | None = None,
           title: str | None = None, note: str = "") -> dict[str, Any]:
    """İçerik/başlık günceller — içerik değişirse yeni sürüm açılır."""
    d = _dir(aid)
    if d is None:
        return {"ok": False, "error": "eser bulunamadı"}
    meta = _read_meta(d)
    if meta is None:
        return {"ok": False, "error": "meta okunamadı"}
    if title is not None:
        meta["title"] = str(title)[:200]
    if content is not None:
        content = str(content)[:MAX_CONTENT]
        _content_path(d, meta).write_text(content, encoding="utf-8")
        _snapshot(d, meta, note or "güncellendi")
    meta["updated_ts"] = time.time()
    _write_meta(d, meta)
    return {"ok": True, "artifact": _public(meta, d)}


def get(aid: str) -> dict[str, Any] | None:
    d = _dir(aid)
    if d is None:
        return None
    meta = _read_meta(d)
    if meta is None:
        return None
    out = _public(meta, d)
    try:
        out["content"] = _content_path(d, meta).read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        out["content"] = ""
    return out


def listing(*, conversation_id: str = "", limit: int = 200
            ) -> list[dict[str, Any]]:
    out = []
    try:
        for d in sorted(ROOT.iterdir(), key=lambda p: p.stat().st_mtime,
                        reverse=True):
            if not d.is_dir():
                continue
            meta = _read_meta(d)
            if meta is None:
                continue
            if conversation_id and \
                    str(meta.get("conversation_id") or "") != \
                    str(conversation_id):
                continue
            out.append(_public(meta, d))
            if len(out) >= limit:
                break
    except OSError:
        pass
    return out


def delete(aid: str) -> bool:
    d = _dir(aid)
    if d is None:
        return False
    import shutil
    shutil.rmtree(d, ignore_errors=True)
    return True


def versions(aid: str) -> list[dict[str, Any]] | None:
    """Sürüm listesi — eser yoksa None."""
    d = _dir(aid)
    if d is None:
        return None
    meta = _read_meta(d)
    if meta is None:
        return None
    return list(meta.get("versions") or [])


def version_content(aid: str, v: int) -> str | None:
    d = _dir(aid)
    if d is None:
        return None
    meta = _read_meta(d)
    if meta is None:
        return None
    f = d / "versions" / f"v{int(v)}{_ext(meta.get('kind') or 'text')}"
    try:
        return f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
