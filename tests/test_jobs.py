"""Arka plan iş kayıt defteri testleri."""

import json
import time

import pytest

from jarviscore.core import jobs


@pytest.fixture(autouse=True)
def _tmp_jobs(tmp_path, monkeypatch):
    f = tmp_path / "jobs.json"
    monkeypatch.setattr(jobs, "JOBS_FILE", f)
    yield f


def test_start_done():
    jid = jobs.start("test", "deneme", lambda: True)
    deadline = time.time() + 5
    while time.time() < deadline:
        j = next(x for x in jobs.list_jobs() if x["id"] == jid)
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "done"
    assert j["ts_end"]


def test_start_failed_on_false():
    jid = jobs.start("test", "başarısız", lambda: False)
    deadline = time.time() + 5
    j = None
    while time.time() < deadline:
        j = next(x for x in jobs.list_jobs() if x["id"] == jid)
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "failed"
    assert "başarısız" in j["detail"]


def test_start_exception_marks_failed():
    def boom():
        raise RuntimeError("patladı")
    jid = jobs.start("test", "hata", boom)
    deadline = time.time() + 5
    j = None
    while time.time() < deadline:
        j = next(x for x in jobs.list_jobs() if x["id"] == jid)
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "failed"
    assert "patladı" in j["detail"]


def test_running_listed_first():
    ev = __import__("threading").Event()
    jid = jobs.start("test", "uzun iş", lambda: ev.wait(30) or True)
    try:
        items = jobs.list_jobs()
        assert items[0]["id"] == jid
        assert items[0]["status"] == "running"
    finally:
        ev.set()
        # Thread'in son _patch'i bitmeden test bitmesin — sonraki
        # testin JOBS_FILE'ına geç yazmasın (v2.2.7 race fix).
        deadline = time.time() + 5
        while time.time() < deadline:
            j = next((x for x in jobs.list_jobs(500) if x["id"] == jid), None)
            if j and j["status"] != "running":
                break
            time.sleep(0.02)


def test_persistence(tmp_path):
    f = tmp_path / "jobs.json"
    f.write_text(json.dumps([{"id": "x1", "kind": "k", "label": "l",
                              "status": "done", "detail": "",
                              "ts_start": 1, "ts_end": 2}]),
                 encoding="utf-8")
    items = jobs.list_jobs()
    assert items[0]["id"] == "x1"


class TestJobQueueV2:
    def test_recover_marks_stale_running_interrupted(self, tmp_path,
                                                     monkeypatch):
        import jarviscore.core.jobs as jobs
        jf = tmp_path / "jobs.json"
        jf.write_text(json.dumps([
            {"id": "a", "kind": "k", "label": "l", "status": "running",
             "detail": "", "ts_start": 1, "ts_end": None},
            {"id": "b", "kind": "k", "label": "l", "status": "done",
             "detail": "", "ts_start": 1, "ts_end": 2},
        ]), encoding="utf-8")
        monkeypatch.setattr(jobs, "JOBS_FILE", jf)
        n = jobs.recover_interrupted()
        assert n == 1
        items = {j["id"]: j for j in jobs._load()}
        assert items["a"]["status"] == "interrupted"
        assert items["b"]["status"] == "done"

    def test_retry_then_success(self, tmp_path, monkeypatch):
        import jarviscore.core.jobs as jobs
        monkeypatch.setattr(jobs, "JOBS_FILE", tmp_path / "jobs.json")
        calls = []

        def flaky():
            calls.append(1)
            return len(calls) >= 2   # 2. denemede başarılı

        jid = jobs.start("t", "retry", flaky, retries=2, backoff=0.01)
        import time as _t
        for _ in range(100):
            j = next(x for x in jobs.list_jobs(500) if x["id"] == jid)
            if j["status"] != "running":
                break
            _t.sleep(0.02)
        j = next(x for x in jobs.list_jobs(500) if x["id"] == jid)
        assert j["status"] == "done" and j["attempts"] == 2
        assert len(calls) == 2
