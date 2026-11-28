"""Rutinler — yinelenen ajan görevlerinin ürün yüzeyi.

Rutin = `schedule.action == "agent"` taşıyan bir hatırlatıcı kaydı;
tek doğruluk kaynağı ReminderStore'dur (dedup, atomik yazım, next_fire
tümünü miras alır). Bu modül iki şey ekler:

1. Rutin başına çalışma geçmişi (`data/routine_history.json`) —
   scheduler her ajan görevi bitiminde `record()` çağırır.
2. Rutin görünümlü API: liste her kayda `next_fire` + istatistik +
   son sonuçları ekler; `add` isim + görev metnini ayırır
   (hatırlatma metni = ad, `schedule.prompt` = ajana giden görev).

Zamanlama semantiği reminders.next_fire'a delege edilir — ayrı
zamanlayıcı YOK; `_reminder_loop` mevcut `due()` taramasıyla ateşler.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_HM_RE = re.compile(r"^\d{1,2}:\d{2}$")
_ROUTINE_TYPES = {"daily", "weekly", "once", "yearly"}


class RoutineStore:
    """Agent-hatırlatıcıları rutin olarak sunar + çalışma geçmişi tutar."""

    def __init__(self, hist_path: Path | str, reminders: Any, *,
                 max_history: int = 10) -> None:
        self._hist_path = Path(hist_path)
        self._reminders = reminders
        self._max_history = max_history
        self._lock = threading.RLock()

    # -- geçmiş ---------------------------------------------------------------

    def _load_hist(self) -> dict[str, Any]:
        try:
            data = json.loads(self._hist_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_hist(self, data: dict[str, Any]) -> None:
        self._hist_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._hist_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False),
                       encoding="utf-8")
        for attempt in range(5):
            try:
                tmp.replace(self._hist_path)
                return
            except OSError:
                time.sleep(0.05 * (attempt + 1))

    def record(self, rid: str, ok: bool, excerpt: str) -> None:
        """Bir çalıştırma sonucunu geçmişe işler (scheduler çağırır)."""
        excerpt = " ".join(str(excerpt or "").split())[:300]
        with self._lock:
            data = self._load_hist()
            h = data.setdefault(rid, {"run_count": 0, "history": []})
            h["run_count"] = int(h.get("run_count") or 0) + 1
            h["last_run"] = time.time()
            h["last_ok"] = bool(ok)
            h["last_result"] = excerpt
            hist = h.setdefault("history", [])
            hist.append({"ts": h["last_run"], "ok": bool(ok),
                         "excerpt": excerpt})
            del hist[:-self._max_history]
            self._save_hist(data)

    def _hist(self, rid: str) -> dict[str, Any]:
        return self._load_hist().get(rid) or {}

    # -- görünümler -------------------------------------------------------------

    @staticmethod
    def _is_routine(rem: dict) -> bool:
        return (rem.get("schedule") or {}).get("action") == "agent"

    def _enrich(self, rem: dict) -> dict[str, Any]:
        sched = rem.get("schedule") or {}
        h = self._hist(rem["id"])
        nf = self._reminders.next_fire(rem)
        return {
            "id": rem["id"],
            "name": rem.get("text") or "",
            "prompt": sched.get("prompt") or rem.get("text") or "",
            "schedule": {k: v for k, v in sched.items()
                         if k not in ("action", "prompt")},
            "enabled": rem.get("enabled", True),
            "created": rem.get("created"),
            "last_fired": rem.get("last_fired"),
            "next_fire": nf.isoformat() if nf else None,
            "run_count": h.get("run_count", 0),
            "last_run": h.get("last_run"),
            "last_ok": h.get("last_ok"),
            "last_result": h.get("last_result") or "",
            "history": h.get("history") or [],
        }

    def list(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        out = []
        for r in self._reminders.list(enabled_only=enabled_only):
            if self._is_routine(r):
                out.append(self._enrich(r))
        return out

    def get(self, rid: str) -> dict[str, Any] | None:
        rem = self._reminders.get(rid)
        if rem is None or not self._is_routine(rem):
            return None
        return self._enrich(rem)

    def reminder(self, rid: str) -> dict[str, Any] | None:
        """Çalıştırma için ham hatırlatıcı kaydı (acent değilse None)."""
        rem = self._reminders.get(rid)
        return rem if rem is not None and self._is_routine(rem) else None

    # -- CRUD -------------------------------------------------------------------

    @staticmethod
    def _check_schedule(schedule: dict) -> dict:
        typ = str(schedule.get("type") or "daily")
        if typ not in _ROUTINE_TYPES:
            raise ValueError(f"Rutin tipi desteklenmiyor: {typ}")
        out = {"type": typ,
               "time": str(schedule.get("time") or "09:00")}
        hm = out["time"]
        if not _HM_RE.match(hm):
            raise ValueError("Saat HH:MM biçiminde olmalı")
        hh, mm = (int(x) for x in hm.split(":")[:2])
        if hh > 23 or mm > 59:
            raise ValueError("Saat 00:00-23:59 aralığında olmalı")
        if typ == "weekly":
            days = schedule.get("days") or []
            try:
                days = sorted({int(d) for d in days})
            except (TypeError, ValueError):
                raise ValueError("Haftalık rutin için gün listesi gerekli")
            if not days or any(d < 0 or d > 6 for d in days):
                raise ValueError("Günler 0-6 arası olmalı")
            out["days"] = days
        elif typ == "once":
            date = str(schedule.get("date") or "")
            if not re.match(r"^\d{4}-\d{2}-\d{2}", date):
                raise ValueError("Tek seferlik rutin için YYYY-MM-DD "
                                 "tarih gerekli")
            out["date"] = date
        elif typ == "yearly":
            try:
                out["month"] = int(schedule.get("month"))
                out["day"] = int(schedule.get("day"))
            except (TypeError, ValueError):
                raise ValueError("Yıllık rutin için month/day gerekli")
        return out

    def add(self, name: str, prompt: str, schedule: dict, *,
            enabled: bool = True) -> dict[str, Any]:
        name = " ".join(str(name or "").split())[:200]
        prompt = " ".join(str(prompt or "").split())[:400]
        if not name:
            raise ValueError("Rutin adı boş olamaz")
        if not prompt:
            prompt = name
        sched = self._check_schedule(schedule)
        sched["action"] = "agent"
        sched["prompt"] = prompt
        rem = self._reminders.add(name, sched, enabled=enabled)
        return self.get(rem["id"]) or self._enrich(rem)

    def update(self, rid: str, *, name: str | None = None,
               prompt: str | None = None,
               schedule: dict | None = None,
               enabled: bool | None = None) -> dict[str, Any] | None:
        cur = self.reminder(rid)
        if cur is None:
            return None
        cur_sched = dict(cur.get("schedule") or {})
        new_sched = dict(cur_sched)
        if schedule is not None:
            checked = self._check_schedule(schedule)
            # tipi değişmediyse gün/tarih gibi tip-özel alanlar temizlenir
            new_sched = {**checked}
        if prompt is not None:
            new_sched["prompt"] = " ".join(str(prompt).split())[:400]
        new_sched["action"] = "agent"
        text = name if name is not None else cur.get("text")
        if text is not None:
            text = " ".join(str(text).split())[:200]
            if not text:
                raise ValueError("Rutin adı boş olamaz")
        rem = self._reminders.update(rid, text=text, schedule=new_sched,
                                     enabled=enabled)
        return self.get(rid) if rem else None

    def remove(self, rid: str) -> bool:
        if self.reminder(rid) is None:
            return False
        with self._lock:
            data = self._load_hist()
            if rid in data:
                del data[rid]
                self._save_hist(data)
        return self._reminders.remove(rid)

    def set_enabled(self, rid: str, enabled: bool) -> bool:
        return bool(self._reminders.set_enabled(rid, enabled)) \
            if self.reminder(rid) is not None else False
