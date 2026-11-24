"""Sistem endpoint'leri — gpu, clipboard, watch, journal, activity.

app.py'den ayrıştırıldı; store/durum nesnelerine `_srv` üzerinden
tembel erişilir.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from jarviscore.core import clipboard as _clipboard
from jarviscore.core import loadwatch as _loadwatch
from jarviscore.core import watchfolders as _watchfolders
from jarviscore.server import app as _srv

router = APIRouter()


class WatchIn(BaseModel):
    path: str
    pattern: str = "*"
    recursive: bool = True


# ---------- sıcak klasörler (watch folders) ----------

@router.get("/api/gpu")
def gpu_status():
    """GPU yük/gözlem durumu — auto-pause kararı + sıcaklık/geçmiş."""
    st = _loadwatch.status()
    return {"busy": st.get("busy"), "util": st.get("util"),
            "mem_used": st.get("mem_used"), "mem_total": st.get("mem_total"),
            "temp_c": st.get("temp_c"), "power_w": st.get("power_w"),
            "external_gpu": st.get("external_gpu") or [],
            "ts": st.get("ts"), "error": st.get("error"),
            "history": _loadwatch.history(60)}


@router.get("/api/clipboard")
def clipboard_history(limit: int = 20):
    return {"items": _clipboard.history(min(limit, 100)),
            "status": _clipboard.status()}


@router.post("/api/clipboard/clear")
def clipboard_clear():
    return {"ok": True, "cleared": _clipboard.clear()}


@router.get("/api/watch")
def watch_list():
    return {"watches": _watchfolders.list_watches()}


@router.post("/api/watch")
def watch_add(body: WatchIn):
    res = _watchfolders.add(body.path, pattern=body.pattern,
                            recursive=body.recursive)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "Eklenemedi"))
    _srv.journal.append("system", f"Watch folder: {body.path}",
                        data={"watch_id": res["watch"]["id"]})
    return res


@router.delete("/api/watch/{wid}")
def watch_remove(wid: str):
    if not _watchfolders.remove(wid):
        raise HTTPException(404, "İzleme kaydı yok")
    return {"ok": True}


@router.post("/api/watch/{wid}/toggle")
def watch_toggle(wid: str, enabled: bool = True):
    if not _watchfolders.set_enabled(wid, enabled):
        raise HTTPException(404, "İzleme kaydı yok")
    return {"ok": True}


@router.get("/api/watch/scan")
def watch_scan_now():
    """Anında tara — scheduler'ı beklemeden yeni dosyaları getir."""
    return {"events": _watchfolders.scan()}


# ---------- günlük ----------

@router.get("/api/journal")
def get_journal(limit: int = 100):
    return {"entries": _srv.journal.tail(limit)}


class FeedbackIn(BaseModel):
    text: str
    detail: str = ""


@router.post("/api/feedback")
def feedback(body: FeedbackIn):
    """Mesaj beğen/beğenme geri bildirimi — günlüğe 'feedback' kaydı düşer."""
    _srv.journal.append("feedback", body.text[:300],
                        data={"detail": body.detail[:500]})
    # O6 — olumlu/olumsuz sinyali hafıza konsolidasyonuna besle
    try:
        from jarviscore.core.memory_consolidation import record_feedback
        record_feedback("up" if body.text.strip().startswith("👍") else "down",
                        body.text, body.detail)
    except Exception:
        pass
    return {"ok": True}


# ---------- canlı işlem durumu ----------

@router.get("/api/activity")
def activity():
    """Süren arka plan işlemlerini döner (arayüz canlı durum çubuğu)."""
    now = time.time()
    with _srv._ACTIVITY_LOCK:
        stale = [k for k, v in _srv._ACTIVITIES.items()
                 if now - v["ts"] > 300]
        for k in stale:
            _srv._ACTIVITIES.pop(k, None)
        return {"items": [{"key": k, "text": v["text"]}
                          for k, v in _srv._ACTIVITIES.items()]}
