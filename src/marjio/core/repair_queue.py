"""Onarım kuyruğu — kullanıcı onaylı gece onarım görevleri.

Öneri motoru hata örüntüsü gördüğünde "gece onarımı" çipi üretir;
kullanıcı onaylarsa görev buraya düşer. Gece vardiyası
(`scheduler._night_shift`, 02:00–05:00) kuyruktan günde en fazla bir
görevi ajan turuna çevirir; sonuç journal + sabah brifingine düşer.

Durumlar: pending → running → done | failed. Dosya tabanlı,
tek process varsayımı yeterli (RLock + tmp+replace yazım).
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
QUEUE_FILE = DATA / "repair_queue.json"
MAX_ITEMS = 20


class RepairQueue:
    def __init__(self, path: Path | str = QUEUE_FILE) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()

    def _load(self) -> dict[str, Any]:
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(d, dict) and isinstance(
                        d.get("items"), list):
                    return d
            except Exception:  # noqa: BLE001
                pass
        return {"items": []}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    # -- API ------------------------------------------------------------------

    def add(self, prompt: str, reason: str = "") -> dict:
        item = {"id": uuid.uuid4().hex[:10],
                "prompt": str(prompt or "")[:2000],
                "reason": str(reason or "")[:300],
                "ts": time.time(), "status": "pending",
                "finished_ts": None, "note": ""}
        with self._lock:
            data = self._load()
            data["items"].append(item)
            data["items"] = data["items"][-MAX_ITEMS:]
            self._save(data)
        return dict(item)

    def list(self, *, status: str | None = None,
             limit: int = 30) -> list[dict]:
        with self._lock:
            items = list(self._load()["items"])
        if status:
            items = [i for i in items if i.get("status") == status]
        items.sort(key=lambda i: i.get("ts") or 0, reverse=True)
        return [dict(i) for i in items[:limit]]

    def remove(self, iid: str) -> bool:
        with self._lock:
            data = self._load()
            before = len(data["items"])
            data["items"] = [i for i in data["items"]
                             if i.get("id") != iid]
            if len(data["items"]) == before:
                return False
            self._save(data)
            return True

    def next_pending(self) -> dict | None:
        """Sıradaki bekleyen görevi 'running' yapıp döndürür."""
        with self._lock:
            data = self._load()
            for i in data["items"]:
                if i.get("status") == "pending":
                    i["status"] = "running"
                    self._save(data)
                    return dict(i)
            return None

    def finish(self, iid: str, ok: bool, note: str = "") -> None:
        with self._lock:
            data = self._load()
            for i in data["items"]:
                if i.get("id") == iid:
                    i["status"] = "done" if ok else "failed"
                    i["finished_ts"] = time.time()
                    i["note"] = str(note or "")[:300]
                    self._save(data)
                    return


repair_queue = RepairQueue()
