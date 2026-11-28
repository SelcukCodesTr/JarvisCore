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
    k = dod._key("C:\proje")
    dod._running.add(k)
    assert dod.maybe_repair("C:\proje", project_id=None,
                            summary="x") is None
    assert _jobs_spy == []


# ── DoD v2: genel koşul döngüsü ──────────────────────────────────────


@pytest.fixture(autouse=True)
def _tmp_goals(tmp_path, monkeypatch):
    monkeypatch.setattr(dod, "GOALS_STORE",
                        tmp_path / "dod_goals.json")
    monkeypatch.setattr(dod, "_goal_running", set())
    yield


@pytest.fixture
def _efsane(monkeypatch):
    monkeypatch.setattr(dod, "goal_level_ok", lambda: True)


def test_parse_condition():
    assert dod.parse_condition("pytest")["type"] == "pytest"
    assert dod.parse_condition("dosya src/x.py")["arg"] == "src/x.py"
    c = dod.parse_condition("icerik README.md merhaba dünya")
    assert c["type"] == "contains" and c["text"] == "merhaba dünya"
    assert dod.parse_condition("komut echo hi")["type"] == "command"
    assert dod.parse_condition("bilmiyorum") is None
    assert dod.parse_condition("") is None


def test_add_goal_requires_efsane(tmp_path, monkeypatch):
    monkeypatch.setattr(dod, "goal_level_ok", lambda: False)
    res = dod.add_goal("t", "pytest", "hedef", project_id=None,
                       root=tmp_path)
    assert not res["ok"] and res.get("locked")


def test_add_goal_rejects_bad_condition(_efsane, tmp_path):
    res = dod.add_goal("t", "saçma koşul", "h", project_id=None,
                       root=tmp_path)
    assert not res["ok"] and "Koşul" in res["error"]


def test_add_and_list_goal(_efsane, tmp_path):
    res = dod.add_goal("testler", "pytest", "hepsi yeşil",
                       project_id=None, root=tmp_path)
    assert res["ok"]
    goals = dod.list_goals()
    assert len(goals) == 1 and goals[0]["cond"]["type"] == "pytest"


def test_file_condition_check(tmp_path):
    (tmp_path / "a.txt").write_text("merhaba", encoding="utf-8")
    assert dod._check({"type": "file", "arg": "a.txt"},
                      tmp_path) == (True, str(tmp_path / "a.txt"))
    ok, _ = dod._check({"type": "contains", "path": "a.txt",
                        "text": "merhaba"}, tmp_path)
    assert ok
    ok2, _ = dod._check({"type": "contains", "path": "a.txt",
                         "text": "yok"}, tmp_path)
    assert not ok2
    # root dışına çıkış engellenir
    ok3, det = dod._check({"type": "file", "arg": "../x"}, tmp_path)
    assert not ok3


def test_tick_fires_job_when_due(_efsane, _jobs_spy, tmp_path,
                                 monkeypatch):
    monkeypatch.setattr(dod, "_check",
                        lambda c, r: (False, "devam"))
    dod.add_goal("g1", "dosya a.txt", "a.txt olsun",
                 project_id=None, root=tmp_path)
    dod.tick()
    assert len(_jobs_spy) == 1
    assert _jobs_spy[0]["kind"] == "dod-goal"
    # cooldown'da tekrar ateşlenmez
    dod.tick()
    assert len(_jobs_spy) == 1


def test_goal_cycle_marks_done(_efsane, tmp_path, monkeypatch):
    """Koşul sağlanırsa döngü 'done' olur, ajan turu çalışmaz."""
    calls = []
    monkeypatch.setattr(
        "marjio.server.app._chat_impl",
        lambda *a, **k: calls.append(1) or {"reply": "x"})
    dod.add_goal("g2", "dosya a.txt", "a.txt olsun",
                 project_id=None, root=tmp_path)
    (tmp_path / "a.txt").write_text("x")
    g = dod.list_goals()[0]
    dod._goal_cycle(g)
    st = dod.list_goals()[0]
    assert st["status"] == "done" and not calls


def test_goal_cycle_no_progress_stops(_efsane, tmp_path, monkeypatch):
    """Parmak izi değişmeyen turlar PROGRESS_WINS'te durur."""
    monkeypatch.setattr(dod, "_fingerprint", lambda r: "same")
    monkeypatch.setattr(dod, "_check",
                        lambda c, r: (False, "hayır"))
    import marjio.server.app as _srv
    monkeypatch.setattr(_srv, "_chat_impl",
                        lambda *a, **k: {"reply": "bir şey"})
    monkeypatch.setattr(_srv, "_persist_chat",
                        lambda b, r: r)
    dod.add_goal("g3", "dosya yok.txt", "h", project_id=None,
                 root=tmp_path)
    for _ in range(dod.PROGRESS_WINS):
        g = dod.list_goals()[0]
        if g["status"] != "active":
            break
        dod._goal_cycle(g)
        # next_run cooldown'unu sıfırla ki sonraki çağrı koşul
        # kontrolünden geçebilsin
        with dod._lock:
            d = dod._goals_load()
            d["g3"]["next_run"] = 0
            dod._goals_save(d)
    st = dod.list_goals()[0]
    assert st["status"] in ("stopped", "done")


def test_stop_goal(_efsane, tmp_path):
    dod.add_goal("g4", "pytest", "h", project_id=None, root=tmp_path)
    assert dod.stop_goal("g4")["ok"]
    assert dod.list_goals()[0]["status"] == "stopped"
    assert dod.stop_goal("g4", remove=True)["ok"]
    assert dod.list_goals() == []
