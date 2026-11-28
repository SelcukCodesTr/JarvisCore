"""Rutinler — RoutineStore + /api/routines testleri.

Rutin = schedule.action=="agent" hatırlatıcısı; tek doğruluk kaynağı
ReminderStore, RoutineStore görünüm + routine_history.json geçmişi.
"""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import marjio.server.app as srv
from marjio.core.reminders import ReminderStore
from marjio.core.routines import RoutineStore
from marjio.server.routes import routines as rt


@pytest.fixture()
def store(tmp_path):
    rem = ReminderStore(tmp_path / "reminders.json")
    return RoutineStore(tmp_path / "routine_history.json", rem), rem


class _FakeJournal:
    def __init__(self):
        self.entries = []

    def append(self, kind, text, data=None):
        self.entries.append((kind, text))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    rem = ReminderStore(tmp_path / "reminders.json")
    routines = RoutineStore(tmp_path / "routine_history.json", rem)
    fired = []
    monkeypatch.setattr(srv, "routines", routines)
    monkeypatch.setattr(srv, "reminders", rem)
    monkeypatch.setattr(srv, "journal", _FakeJournal())
    monkeypatch.setattr(srv, "_fire_agent_action",
                        lambda r, s: fired.append(r["id"]))
    app = FastAPI()
    app.include_router(rt.router)
    return TestClient(app), routines, fired


# --- store ------------------------------------------------------------------

def test_add_list_enrich(store):
    rs, rem = store
    # ajanın görmediği sıradan hatırlatma rutin sayılmaz
    rem.add("su iç", {"type": "daily", "time": "09:00"})
    r = rs.add("Sabah brifingi", "TR haberlerini özetle",
               {"type": "daily", "time": "08:00"})
    assert r["name"] == "Sabah brifingi"
    assert r["prompt"] == "TR haberlerini özetle"
    assert r["schedule"] == {"type": "daily", "time": "08:00"}
    assert r["next_fire"] is not None
    assert r["run_count"] == 0

    lst = rs.list()
    assert len(lst) == 1 and lst[0]["id"] == r["id"]
    # ham kayıt gerçekten agent action taşıyor
    raw = rem.get(r["id"])
    assert raw["schedule"]["action"] == "agent"
    assert raw["schedule"]["prompt"] == "TR haberlerini özetle"


def test_add_validation(store):
    rs, _ = store
    with pytest.raises(ValueError):
        rs.add("", "x", {"type": "daily", "time": "09:00"})
    with pytest.raises(ValueError):
        rs.add("x", "y", {"type": "hourly", "time": "09:00"})
    with pytest.raises(ValueError):
        rs.add("x", "y", {"type": "weekly", "time": "09:00"})
    with pytest.raises(ValueError):
        rs.add("x", "y", {"type": "daily", "time": "25:99"})
    with pytest.raises(ValueError):
        rs.add("x", "y", {"type": "once", "time": "09:00"})


def test_weekly_and_once(store):
    rs, _ = store
    w = rs.add("Cuma raporu", "satışları derle",
               {"type": "weekly", "time": "18:00", "days": [4]})
    assert w["schedule"]["days"] == [4]
    o = rs.add("Tek sefer", "kontrol et",
               {"type": "once", "time": "15:00", "date": "2030-01-05"})
    assert o["schedule"]["date"] == "2030-01-05"


def test_update_remove_toggle(store):
    rs, _ = store
    r = rs.add("Eski", "eski görev", {"type": "daily", "time": "09:00"})
    u = rs.update(r["id"], name="Yeni ad", prompt="yeni görev",
                  schedule={"type": "weekly", "time": "10:00",
                            "days": [0, 2]})
    assert u["name"] == "Yeni ad" and u["prompt"] == "yeni görev"
    assert u["schedule"]["days"] == [0, 2]
    assert rs.set_enabled(r["id"], False)
    assert rs.get(r["id"])["enabled"] is False
    # agent olmayan kayda rutin muamelesi yok
    assert rs.update("yok", name="x") is None
    rs.record(r["id"], True, "tamam")
    assert rs.remove(r["id"])
    assert rs.get(r["id"]) is None
    # geçmiş de temizlendi
    assert not rs._hist(r["id"])


def test_record_history_cap(store, tmp_path):
    rs, _ = store
    rs._max_history = 3
    r = rs.add("R", "görev", {"type": "daily", "time": "09:00"})
    for i in range(5):
        rs.record(r["id"], i % 2 == 0, f"sonuç {i}")
    g = rs.get(r["id"])
    assert g["run_count"] == 5
    assert g["last_ok"] is True            # son kayıt i=4 → True
    assert g["last_result"] == "sonuç 4"
    assert len(g["history"]) == 3
    assert g["history"][-1]["excerpt"] == "sonuç 4"


# --- API --------------------------------------------------------------------

def test_api_crud_and_run(client):
    c, rs, fired = client
    r = c.post("/api/routines", json={
        "name": "Sabah taraması", "prompt": "haberleri özetle",
        "type": "daily", "time": "08:30"})
    assert r.status_code == 200 and r.json()["ok"]
    rid = r.json()["routine"]["id"]

    lst = c.get("/api/routines").json()["routines"]
    assert len(lst) == 1 and lst[0]["prompt"] == "haberleri özetle"

    r = c.post(f"/api/routines/{rid}/run")
    assert r.status_code == 200 and fired == [rid]

    r = c.post(f"/api/routines/{rid}/toggle?enabled=false")
    assert r.status_code == 200
    assert c.get("/api/routines").json()["routines"][0]["enabled"] is False

    r = c.put(f"/api/routines/{rid}", json={
        "name": "Akşam taraması", "type": "weekly", "time": "20:00",
        "days": [0, 1, 2, 3, 4]})
    assert r.status_code == 200
    assert r.json()["routine"]["name"] == "Akşam taraması"

    assert c.delete(f"/api/routines/{rid}").status_code == 200
    assert c.get("/api/routines").json()["routines"] == []
    assert c.post(f"/api/routines/{rid}/run").status_code == 404


def test_api_validation(client):
    c, _, _ = client
    r = c.post("/api/routines", json={
        "name": "x", "type": "weekly", "time": "09:00"})
    assert r.status_code == 400
    r = c.post("/api/routines", json={
        "name": "x", "type": "daily", "time": "99:99"})
    assert r.status_code == 400


def test_history_persisted(tmp_path):
    rem = ReminderStore(tmp_path / "reminders.json")
    hist = tmp_path / "routine_history.json"
    rs = RoutineStore(hist, rem)
    r = rs.add("R", "görev", {"type": "daily", "time": "09:00"})
    rs.record(r["id"], True, "bitti")
    data = json.loads(hist.read_text(encoding="utf-8"))
    assert data[r["id"]]["run_count"] == 1
    # yeniden açılan store geçmişi görür
    rs2 = RoutineStore(hist, rem)
    assert rs2.get(r["id"])["run_count"] == 1
