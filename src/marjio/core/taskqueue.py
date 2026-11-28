"""Kalıcı görev kuyruğu — uzun işler restart'ta kaybolmaz.

Medya/model işleri gibi dakikalar süren operasyonlar JSON dosyasında
saklanır: öncelik, bağımlılık, cancel ve durum takibi. Uygulama kapansa
bile kuyruk durumu korunur; 'running' kalan işler restart'ta 'interrupted'
olarak işaretlenir (yeniden deneme kullanıcı onayıyla).
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
QUEUE_FILE = DATA / "taskqueue.json"

VALID_STATUS = {"queued", "running", "done", "failed", "cancelled",
                "interrupted"}


class TaskQueue:
    def __init__(self, path: Path | str = QUEUE_FILE) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    # -- kalıcılık ---------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"tasks": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)

    def recover(self) -> int:
        """Açılışta 'running' kalan işleri 'interrupted' yapar."""
        with self._lock:
            data = self._load()
            n = 0
            for t in data["tasks"].values():
                if t.get("status") == "running":
                    t["status"] = "interrupted"
                    t["ended_at"] = time.time()
                    n += 1
            if n:
                self._save(data)
            return n

    # -- API -----------------------------------------------------------------

    def enqueue(self, kind: str, payload: dict[str, Any] | None = None,
                *, priority: int = 5, depends_on: str | None = None) -> dict:
        with self._lock:
            data = self._load()
            tid = uuid.uuid4().hex[:12]
            task = {
                "id": tid, "kind": kind, "payload": payload or {},
                "priority": priority, "depends_on": depends_on,
                "status": "queued",
                "created_at": time.time(), "started_at": None,
                "ended_at": None, "result": None, "error": None,
            }
            data["tasks"][tid] = task
            self._save(data)
            return task

    def get(self, tid: str) -> dict | None:
        return self._load()["tasks"].get(tid)

    def list(self, *, status: str | None = None) -> list[dict]:
        tasks = list(self._load()["tasks"].values())
        if status:
            tasks = [t for t in tasks if t["status"] == status]
        return sorted(tasks, key=lambda t: (-t["priority"],
                                            t["created_at"]))

    def next_queued(self) -> dict | None:
        """Önceliği en yüksek, bağımlılığı sağlanmış ilk işi döndürür."""
        data = self._load()
        tasks = data["tasks"]
        candidates = [t for t in tasks.values()
                      if t["status"] == "queued"
                      and (not t.get("depends_on")
                           or tasks.get(t["depends_on"], {})
                           .get("status") == "done")]
        if not candidates:
            return None
        return max(candidates, key=lambda t: (t["priority"],
                                              -t["created_at"]))

    def _update(self, tid: str, **fields) -> dict | None:
        with self._lock:
            data = self._load()
            t = data["tasks"].get(tid)
            if not t:
                return None
            t.update(fields)
            self._save(data)
            return t

    def mark_running(self, tid: str) -> dict | None:
        return self._update(tid, status="running", started_at=time.time())

    def finish(self, tid: str, result: Any = None) -> dict | None:
        return self._update(tid, status="done", result=result,
                            ended_at=time.time())

    def fail(self, tid: str, error: str) -> dict | None:
        return self._update(tid, status="failed", error=error,
                            ended_at=time.time())

    def cancel(self, tid: str) -> dict | None:
        t = self.get(tid)
        if not t or t["status"] in ("done", "failed", "cancelled"):
            return t
        return self._update(tid, status="cancelled", ended_at=time.time())


queue = TaskQueue()
