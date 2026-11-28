"""DoD onarım döngüsü testleri — seviye kapısı + devre kesiciler."""

import json

import pytest

from marjio.core import dod


@pytest.fixture(autouse=True)
def _tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(dod, "STORE", tmp_path / "dod_state.json")
    monkeypatch.setattr(dod, "_running", set())
    yield


@pytest.fixture
def _jobs_spy(monkeypatch):
    """jobs.start'ı gerçek iş parçacığı açmadan yakala."""
    calls = []
    monkeypatch.setattr(
        "marjio.core.jobs.start",
        lambda kind, title, fn: calls.append(
            {"kind": kind, "title": title, "fn": fn}) or "jid-1")
    return calls


def test_toz_level_blocks_repair(monkeypatch):
    monkeypatch.setattr(dod, "_level_ok", lambda: False)
    assert dod.maybe_repair("C:\\proje", project_id=None,
                            summary="3 failed") is None


@pytest.fixture
def _level_up(monkeypatch):
    monkeypatch.setattr(dod, "_level_ok", lambda: True)


def test_repair_schedules_job(_level_up, _jobs_spy):
    jid = dod.maybe_repair("C:\\proje", project_id="p1",
                           summary="2 failed, 1 error")
    assert jid == "jid-1"
    assert _jobs_spy[0]["kind"] == "dod-repair"
    st = json.loads(dod.STORE.read_text(encoding="utf-8"))
    k = next(iter(st))
    assert st[k]["count"] == 1


def test_daily_cap_two(_level_up, _jobs_spy):
    for _ in range(3):
        dod.maybe_repair("C:\\proje", project_id=None, summary="x")
        dod._running.clear()   # önceki iş bitmiş say
    st = json.loads(dod.STORE.read_text(encoding="utf-8"))
    k = next(iter(st))
    assert st[k]["count"] == 2          # tavan
    assert len(_jobs_spy) == 2          # 3. istek planlanmadı


def test_fail_streak_stops(_level_up, _jobs_spy):
    k = dod._key("C:\\proje")
    # 2 başarısız onarım kaydı → devre kesici
    with dod._lock:
        d = dod._load()
        e = dod._entry(d, k)
        e["fails"] = 2
        dod._save(d)
    assert dod.maybe_repair("C:\\proje", project_id=None,
                            summary="x") is None
    assert _jobs_spy == []


def test_note_green_resets_fails(_level_up, _jobs_spy):
    k = dod._key("C:\\proje")
    with dod._lock:
        d = dod._load()
        e = dod._entry(d, k)
        e["fails"] = 1
        dod._save(d)
    dod.note_green("C:\\proje")
    st = json.loads(dod.STORE.read_text(encoding="utf-8"))
    assert st[k]["fails"] == 0


def test_running_lock_blocks_duplicate(_level_up, _jobs_spy):
    k = dod._key("C:\\proje")
    dod._running.add(k)
    assert dod.maybe_repair("C:\\proje", project_id=None,
                            summary="x") is None
    assert _jobs_spy == []
