"""Onay bekleyen işlem endpoint'leri — /api/pending, approve, reject."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException


router = APIRouter()


@router.get("/api/pending")
def pending_actions():
    items = _srv._pending_summary()
    # PLAN-3.0 3.4 — toplu onay ipucu: aynı türden >=3 bekleyen varsa
    # UI "hepsini onayla" önerisi gösterebilir.
    groups: dict[str, int] = {}
    for it in items:
        key = f"{it.get('kind')}:{it.get('tool') or it.get('platform') or ''}"
        groups[key] = groups.get(key, 0) + 1
    bulk = [k for k, n in groups.items() if n >= 3]
    return {"pending": items,
            "count": len(items),
            "groups": groups,
            "suggest_bulk": bool(bulk)}


@router.post("/api/approve")
def approve_actions():
    return {"reply": _srv._approve_pending(),
            "count": len(_srv._pending_tools)}


@router.post("/api/reject")
def reject_actions():
    return {"reply": _srv._reject_pending()}


@router.post("/api/pending/{idx}/approve")
def pending_approve_one(idx: int):
    """Tek bir bekleyen işlemi onaylayıp çalıştırır."""
    kw = _srv._pending_pop(idx)
    if kw is None:
        raise HTTPException(404, "Bekleyen işlem yok veya süresi doldu")
    try:
        line = _srv._exec_pending_kw(kw)
    except Exception as e:  # noqa: BLE001
        line = f"⚠ İşlem hatası: {e}"
    return {"reply": line, "count": len(_srv._pending_tools)}


@router.post("/api/pending/{idx}/reject")
def pending_reject_one(idx: int):
    """Tek bir bekleyen işlemi reddeder."""
    kw = _srv._pending_pop(idx)
    if kw is None:
        raise HTTPException(404, "Bekleyen işlem yok veya süresi doldu")
    # PLAN-3.0 Faz 3.1 — tekil red de örüntüye işlenir
    try:
        if not kw.get("kind"):
            from marjio.core import approval_patterns as _ap  # noqa: PLC0415
            _ap.record_tool(kw.get("tool") or "",
                            kw.get("path") or kw.get("command") or "",
                            approved=False)
    except Exception:
        pass
    return {"reply": "İşlem reddedildi.", "count": len(_srv._pending_tools)}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
