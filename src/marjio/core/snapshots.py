"""Anlık durum kaydı — settings + aktif model + politika modu.

`data/snapshots.json`: [{id, name, ts, data:{settings, active_model,
policy_mode}}]. Geri yükleme app.py'de uygulanır (settings.update,
ACTIVE_MODEL_FILE, engine.mode).
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

DATA_PATH = Path(__file__).resolve().parents[3] / "data" / "snapshots.json"
MAX_SNAPS = 50

_store: list[dict[str, Any]] | None = None


def _load() -> list[dict[str, Any]]:
    global _store
    if _store is None:
        try:
            _store = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        except Exception:
            _store = []
    return _store


def _save() -> None:
    try:
        DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = DATA_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(_store, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(DATA_PATH)
    except Exception:
        pass


def create(name: str, data: dict[str, Any],
           note: str = "") -> dict[str, Any]:
    rec = {"id": uuid.uuid4().hex[:10], "name": (name or "").strip()
           or time.strftime("snapshot %H:%M"),
           "ts": time.time(), "data": data,
           "note": (note or "").strip()[:200]}
    snaps = _load()
    snaps.append(rec)
    del snaps[:-MAX_SNAPS]
    _save()
    return {"ok": True, "snapshot": public(rec)}


def public(s: dict[str, Any]) -> dict[str, Any]:
    keys = list((s.get("data") or {}).keys())
    return {"id": s["id"], "name": s["name"], "ts": s["ts"],
            "note": s.get("note") or "", "keys": keys}


def list_snaps() -> list[dict[str, Any]]:
    return [public(s) for s in reversed(_load())]


def get(snap_id: str) -> dict[str, Any] | None:
    for s in _load():
        if s["id"] == snap_id:
            return s
    return None


def remove(snap_id: str) -> bool:
    global _store
    snaps = _load()
    n = len(snaps)
    _store = [s for s in snaps if s["id"] != snap_id]
    if len(_store) != n:
        _save()
        return True
    return False
