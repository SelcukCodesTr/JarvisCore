"""Rutin endpoint'leri — yinelenen ajan görevleri (schedule.action=agent).

Tek doğruluk kaynağı ReminderStore'dur; RoutineStore görünüm +
geçmiş katmanıdır. "Şimdi çalıştır" mevcut `_fire_agent_action`
üzerinden arka plan işine düşer.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()


class RoutineIn(BaseModel):
    name: str
    prompt: str | None = None
    type: str = "daily"          # daily | weekly | once | yearly
    time: str = "09:00"
    days: list[int] | None = None
    date: str | None = None
    month: int | None = None
    day: int | None = None
    enabled: bool = True


def _sched(body: RoutineIn) -> dict:
    s: dict = {"type": body.type, "time": body.time}
    if body.days:
        s["days"] = body.days
    if body.date:
        s["date"] = body.date
    if body.month and body.day:
        s["month"], s["day"] = body.month, body.day
    return s


@router.get("/api/routines")
def list_routines():
    return {"routines": _srv.routines.list()}


@router.post("/api/routines")
def add_routine(body: RoutineIn):
    try:
        r = _srv.routines.add(body.name, body.prompt or "",
                              _sched(body), enabled=body.enabled)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _srv.journal.append("system", f"Rutin eklendi: {body.name[:80]}",
                        data={"routine_id": r["id"]})
    return {"ok": True, "routine": r}


@router.put("/api/routines/{rid}")
def update_routine(rid: str, body: RoutineIn):
    try:
        r = _srv.routines.update(
            rid, name=body.name, prompt=body.prompt,
            schedule=_sched(body), enabled=body.enabled)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if r is None:
        raise HTTPException(404, "Rutin yok")
    _srv.journal.append("system", f"Rutin güncellendi: {body.name[:60]}")
    return {"ok": True, "routine": r}


@router.delete("/api/routines/{rid}")
def del_routine(rid: str):
    if not _srv.routines.remove(rid):
        raise HTTPException(404, "Rutin yok")
    _srv.journal.append("system", f"Rutin silindi: {rid}")
    return {"ok": True}


@router.post("/api/routines/{rid}/toggle")
def toggle_routine(rid: str, enabled: bool = True):
    if not _srv.routines.set_enabled(rid, enabled):
        raise HTTPException(404, "Rutin yok")
    return {"ok": True}


@router.post("/api/routines/{rid}/run")
def run_routine_now(rid: str):
    rem = _srv.routines.reminder(rid)
    if rem is None:
        raise HTTPException(404, "Rutin yok")
    sched = rem.get("schedule") or {}
    _srv._fire_agent_action(rem, sched)
    _srv.journal.append("system",
                        f"Rutin elle tetiklendi: {rem.get('text', '')[:60]}",
                        data={"routine_id": rid})
    return {"ok": True}


from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
