"""Hatırlatma + bildirim endpoint'leri — app.py'den ayrıştırıldı.

Store örnekleri app.py'de yaşar (tek gerçek kaynak); burada yalnızca
HTTP katmanı bulunur.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core.reminders import norm_special, special_days

router = APIRouter()

_REM_SCHED_KEYS = {"type", "time", "days", "month", "day", "date",
                   "special", "action", "prompt", "weather"}


class ReminderIn(BaseModel):
    text: str
    type: str = "daily"
    time: str = "09:00"
    days: list[int] | None = None
    month: int | None = None
    day: int | None = None
    date: str | None = None
    special: str | None = None
    action: str | None = None      # "video" → medya üretimi tetikler
    prompt: str | None = None      # video promptu (varsayılan: text)
    weather: bool = False          # günlük hava durumu raporu ekler
    briefing: bool = False         # günlük brifing içeriği üretir
    enabled: bool = True


def _rem_sched(body: ReminderIn, cur_sched: dict | None = None) -> dict:
    """ReminderIn → schedule dict. 'briefing' tipi günlük+briefing
    bayrağına normalize edilir; PUT'ta formun yönetmediği anahtarlar
    (mevcut programdan) korunur."""
    sched = {"type": body.type, "time": body.time}
    if body.days:
        sched["days"] = body.days
    if body.month and body.day:
        sched["month"], sched["day"] = body.month, body.day
    if body.date:
        sched["date"] = body.date
    if body.special:
        key = norm_special(body.special)
        if not key:
            raise HTTPException(400, f"Bilinmeyen özel gün: {body.special}")
        sched["special"] = key
    if body.action:
        sched["action"] = body.action
    if body.prompt:
        sched["prompt"] = body.prompt
    if body.weather or body.type == "weather":
        sched["type"] = "daily"
        sched["weather"] = True
    if cur_sched:
        for k, v in cur_sched.items():
            if k not in _REM_SCHED_KEYS:
                sched[k] = v
    # brifing isteği merge'den sonra — açık talep her zaman kazanır
    if body.briefing or body.type in ("briefing", "ozet", "brief"):
        sched["type"] = "daily"
        sched["briefing"] = True
    return sched


@router.get("/api/reminders")
def list_reminders():
    out = []
    for r in _srv.reminders.list():
        nf = _srv.reminders.next_fire(r)
        out.append({**r, "next_fire": nf.isoformat() if nf else None})
    missed_ids = {r["id"] for r in _srv.reminders.missed()}
    return {"reminders": out,
            "missed_ids": sorted(missed_ids),
            "special_days": special_days(time.localtime().tm_year)}


@router.post("/api/reminders/{rid}/fire-now")
def fire_reminder_now(rid: str):
    """Hatırlatıcıyı zamanlamasından bağımsız elle ateşler —
    kaçan/özel kayıtlar için manuel çalıştırma."""
    rem = next((x for x in _srv.reminders.list() if x.get("id") == rid),
               None)
    if rem is None:
        raise HTTPException(404, "Hatırlatma yok")
    from marjio.server import scheduler as _sch  # noqa: PLC0415
    _sch._fire_reminder(rem)
    return {"ok": True}


@router.post("/api/reminders")
def add_reminder(body: ReminderIn):
    sched = _rem_sched(body)
    try:
        r = _srv.reminders.add(body.text, sched, enabled=body.enabled)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _srv.journal.append("system", f"Hatırlatma eklendi: {body.text[:80]}",
                        data={"reminder_id": r["id"]})
    return {"ok": True, "reminder": r}


@router.put("/api/reminders/{rid}")
def update_reminder(rid: str, body: ReminderIn):
    cur = next((x for x in _srv.reminders.list() if x.get("id") == rid),
               None)
    sched = _rem_sched(body, cur_sched=(cur or {}).get("schedule"))
    try:
        r = _srv.reminders.update(rid, text=body.text, schedule=sched,
                                  enabled=body.enabled)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if r is None:
        raise HTTPException(404, "Hatırlatma yok")
    _srv.journal.append("system",
                        f"Hatırlatma güncellendi: {r['text'][:60]}")
    return {"ok": True, "reminder": r}


@router.delete("/api/reminders/{rid}")
def del_reminder(rid: str):
    if not _srv.reminders.remove(rid):
        raise HTTPException(404, "Hatırlatma yok")
    _srv.journal.append("system", f"Hatırlatma silindi: {rid}")
    return {"ok": True}


@router.post("/api/reminders/{rid}/toggle")
def toggle_reminder(rid: str, enabled: bool = True):
    if not _srv.reminders.set_enabled(rid, enabled):
        raise HTTPException(404, "Hatırlatma yok")
    return {"ok": True}


@router.get("/api/notifications")
def list_notifications(unread: bool = False, limit: int = 100,
                       q: str = ""):
    limit = max(1, min(int(limit), 300))
    return {"notifications":
            _srv.reminders.notifications(unread_only=unread,
                                         limit=limit, q=q),
            "unread":
            len(_srv.reminders.notifications(unread_only=True))}


@router.get("/api/notifications/hours")
def notifications_hours(hours: float = 24):
    """Son N saatin saatlik bildirim sayıları — panel zaman
    çizelgesi grafiği (journal/hours ile aynı bucket düzeni)."""
    return _srv.reminders.notifications_hours(hours)


@router.get("/api/notifications/export")
def notifications_export():
    """Tüm bildirim akışını (son 300) JSON olarak verir — panel
    istemcide blob'a çevirip indirir."""
    return {"exported_at": time.time(),
            "notifications": _srv.reminders.notifications(limit=300)}


@router.get("/api/notifications/muted")
def muted_patterns():
    return {"patterns": _srv.reminders.muted_patterns()}


class MuteIn(BaseModel):
    pattern: str


@router.post("/api/notifications/muted")
def mute_pattern(body: MuteIn):
    if not _srv.reminders.mute_pattern(body.pattern):
        raise HTTPException(400, "Geçersiz veya zaten var")
    return {"ok": True}


@router.delete("/api/notifications/muted/{pattern}")
def unmute_pattern(pattern: str):
    if not _srv.reminders.unmute_pattern(pattern):
        raise HTTPException(404, "Kalıp yok")
    return {"ok": True}


@router.post("/api/notifications/read")
def read_notifications():
    return {"ok": True, "marked": _srv.reminders.mark_all_read()}


@router.post("/api/notifications/{nid}/read")
def read_notification(nid: str, read: bool = True):
    if not _srv.reminders.set_notification_read(nid, read):
        raise HTTPException(404, "Bildirim yok")
    return {"ok": True}


@router.delete("/api/notifications/{nid}")
def delete_notification(nid: str):
    if not _srv.reminders.delete_notification(nid):
        raise HTTPException(404, "Bildirim yok")
    return {"ok": True}


@router.post("/api/notifications/clear")
def clear_notifications(read_only: bool = False):
    return {"ok": True,
            "removed": _srv.reminders.clear_notifications(
                read_only=read_only)}


@router.post("/api/test-notify")
def test_notify():
    """Toast + uygulama bildirimi testi."""
    n = _srv.reminders.notify("Marjio testi",
                              "Bildirim sistemi çalışıyor.", kind="test")
    ok = _srv._notify.toast("Marjio",
                            "Bildirim testi — sistem çalışıyor.")
    return {"ok": True, "toast": ok, "notification": n}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
