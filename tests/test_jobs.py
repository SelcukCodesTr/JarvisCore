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


def test_persistence(tmp_path):
    f = tmp_path / "jobs.json"
    f.write_text(json.dumps([{"id": "x1", "kind": "k", "label": "l",
                              "status": "done", "detail": "",
                              "ts_start": 1, "ts_end": 2}]),
                 encoding="utf-8")
    items = jobs.list_jobs()
    assert items[0]["id"] == "x1"
