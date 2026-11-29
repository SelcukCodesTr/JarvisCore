"""Arka plan iş kayıt defteri — thread'lerin sessiz kaybını görünür kılar.

Kurulum/indirme/poll gibi threading.Thread ile çalışan uzun işler
buraya 'running → done/failed' olarak yazılır. Daemon thread çökerse
bile son durum 'failed' kalır; /api/jobs üzerinden izlenebilir.

v2.2.7: restart'ta 'running' kalan işler 'interrupted' olur
(recover_interrupted), hatalı işler üstel backoff ile yeniden
denenebilir (retries/backoff, 'attempts' alanı).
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


def _load(path: Path | None = None) -> list[dict[str, Any]]:
    try:
        return json.loads((path or JOBS_FILE).read_text(encoding="utf-8"))
    except Exception:
        return []


def _save(jobs: list[dict[str, Any]], path: Path | None = None) -> None:
    try:
        p = path or JOBS_FILE
        tmp = p.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(jobs[-_MAX_JOBS:], ensure_ascii=False, indent=1),
            encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass


def _patch(jid: str, **fields: Any) -> None:
    """Tek mantıksal yazma — load+save aynı path snapshot'ını kullanır.

    JOBS_FILE'ın çalışma ortasında yeniden bağlanması (test monkeypatch,
    nadir config reload) eski dosyanın içeriğini yeni dosyaya taşımasın
    diye path bir kez alınıp tüm işlemde sabit tutulur."""
    with _lock:
        path = JOBS_FILE
        jobs = _load(path)
        for j in jobs:
            if j.get("id") == jid:
                j.update(fields)
                break
        _save(jobs, path)


def update(jid: str, **fields: Any) -> None:
    """Çalışan işin ara durumunu günceller (progress detayı vb.)."""
    _patch(jid, **fields)


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    """En yeni işler önce; çalışanlar başta."""
    with _lock:
        jobs = _load()
    running = [j for j in jobs if j.get("status") == "running"]
    rest = [j for j in jobs if j.get("status") != "running"]
    rest.sort(key=lambda j: j.get("ts_start", 0), reverse=True)
    return (running + rest)[:limit]


def recover_interrupted() -> int:
    """Açılışta: önceki oturumdan 'running' kalan işleri 'interrupted'
    işaretler — restart'ta sessizce kaybolmasınlar (v2.2.7)."""
    n = 0
    with _lock:
        path = JOBS_FILE
        jobs = _load(path)
        for j in jobs:
            if j.get("status") == "running":
                j["status"] = "interrupted"
                j["ts_end"] = time.time()
                j["detail"] = (j.get("detail") or "") + \
                    " [uygulama yeniden başladı]"
                n += 1
        if n:
            _save(jobs, path)
    return n


def delete(jid: str) -> bool:
    """S38/F9 — job silmeyi `_lock` altında read-modify-write yapar."""
    with _lock:
        path = JOBS_FILE
        jobs = _load(path)
        keep = [j for j in jobs if j.get("id") != jid]
        if len(keep) == len(jobs):
            return False
        _save(keep, path)
        return True


def start(kind: str, label: str, fn: Callable[..., Any],
          *args: Any, retries: int = 0, backoff: float = 5.0,
          **kwargs: Any) -> str:
    """fn'i daemon thread'de çalıştırır; iş kimliği döner.

    fn (ok: bool, detail: str) -> None imzalı bir callback alabilir —
    sonda çağrılırsa durum ona göre kapanır; çağırmazsa 'done'.
    retries>0 ise hata/False sonuçta üstel backoff ile yeniden dener
    (deneme sayısı job kaydına 'attempts' olarak yazılır).
    """
    jid = uuid.uuid4().hex[:12]
    job = {"id": jid, "kind": kind, "label": label[:200],
           "status": "running", "detail": "", "attempts": 0,
           "ts_start": time.time(), "ts_end": None}
    with _lock:
        path = JOBS_FILE
        jobs = _load(path)
        jobs.append(job)
        _save(jobs, path)

    # fn `jid` parametresi kabul ediyorsa kendi iş kimliğini alsın —
    # sonuçları iş kaydıyla eşleştiren worker'lar için (örn. bench).
    try:
        import inspect
        _wants_jid = "jid" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        _wants_jid = False

    def _report(ok: bool, detail: str = "") -> None:
        _patch(jid, status="done" if ok else "failed",
               detail=str(detail)[:500], ts_end=time.time())

    def _attempt() -> tuple[bool, str]:
        """Tek deneme — (ok, detail) döner; exception'ı yakalar."""
        try:
            kw = dict(kwargs)
            if _wants_jid:
                kw["jid"] = jid
            res = fn(*args, **kw)
            if res is None:
                return True, ""
            if isinstance(res, bool):
                return res, "" if res else "iş başarısız"
            return True, str(res)[:500]
        except Exception as e:  # noqa: BLE001 — işçi sınırı
            return False, str(e)[:500]

    def _wrap() -> None:
        ok, detail = False, ""
        for i in range(max(0, retries) + 1):
            if i:
                _patch(jid, attempts=i,
                       detail=f"yeniden deneniyor ({i}/{retries})")
                time.sleep(backoff * i)
            ok, detail = _attempt()
            _patch(jid, attempts=i + 1)
            if ok:
                break
        if ok:
            _patch(jid, status="done", detail=detail[:500],
                   ts_end=time.time())
        else:
            _patch(jid, status="failed", detail=detail[:500],
                   ts_end=time.time())

    threading.Thread(target=_wrap, daemon=True,
                     name=f"job-{kind}").start()
    return jid


# S35/F6 — `recover_interrupted()` artık import anında çağrılmaz.
# Import etmek kullanıcı verisini (data/jobs.json) değiştirmemeli;
# gerçek açılışta server/app.py startup hook'u bunu açıkça yapar.
