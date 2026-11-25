"""Arka plan iş kayıt defteri — thread'lerin sessiz kaybını görünür kılar.

Kurulum/indirme/poll gibi threading.Thread ile çalışan uzun işler
buraya 'running → done/failed' olarak yazılır. Daemon thread çökerse
bile son durum 'failed' kalır; /api/jobs üzerinden izlenebilir.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

DATA = Path(__file__).resolve().parents[3] / "data"
JOBS_FILE = DATA / "jobs.json"
_MAX_JOBS = 100

_lock = threading.Lock()


def _load() -> list[dict[str, Any]]:
    try:
        return json.loads(JOBS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save(jobs: list[dict[str, Any]]) -> None:
    try:
        JOBS_FILE.write_text(json.dumps(jobs[-_MAX_JOBS:], ensure_ascii=False,
                                        indent=1), encoding="utf-8")
    except OSError:
        pass


def _patch(jid: str, **fields: Any) -> None:
    with _lock:
        jobs = _load()
        for j in jobs:
            if j.get("id") == jid:
                j.update(fields)
                break
        _save(jobs)


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    """En yeni işler önce; çalışanlar başta."""
    with _lock:
        jobs = _load()
    running = [j for j in jobs if j.get("status") == "running"]
    rest = [j for j in jobs if j.get("status") != "running"]
    rest.sort(key=lambda j: j.get("ts_start", 0), reverse=True)
    return (running + rest)[:limit]


def start(kind: str, label: str, fn: Callable[..., Any],
          *args: Any, **kwargs: Any) -> str:
    """fn'i daemon thread'de çalıştırır; iş kimliği döner.

    fn (ok: bool, detail: str) -> None imzalı bir callback alabilir —
    sonda çağrılırsa durum ona göre kapanır; çağırmazsa 'done'.
    """
    jid = uuid.uuid4().hex[:12]
    job = {"id": jid, "kind": kind, "label": label[:200],
           "status": "running", "detail": "",
           "ts_start": time.time(), "ts_end": None}
    with _lock:
        jobs = _load()
        jobs.append(job)
        _save(jobs)

    def _report(ok: bool, detail: str = "") -> None:
        _patch(jid, status="done" if ok else "failed",
               detail=str(detail)[:500], ts_end=time.time())

    def _wrap() -> None:
        try:
            res = fn(*args, **kwargs)
            # fn raporlamadıysa ve bool/None döndüyse ona göre kapat
            if isinstance(res, bool):
                _report(res, "" if res else "iş başarısız")
            elif res is None:
                _patch(jid, status="done", ts_end=time.time())
            else:
                _patch(jid, status="done", detail=str(res)[:500],
                       ts_end=time.time())
        except Exception as e:  # noqa: BLE001 — işçi sınırı
            _patch(jid, status="failed", detail=str(e)[:500],
                   ts_end=time.time())

    threading.Thread(target=_wrap, daemon=True,
                     name=f"job-{kind}").start()
    return jid
