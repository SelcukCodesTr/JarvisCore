"""Koşul kuralları kontrol merkezi + journal stats baseline testleri."""
import pytest
from fastapi.testclient import TestClient

import marjio.server.app as srv
from marjio.server.app import app
from marjio.core.settings import SettingsStore


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("marjio.server.app.DATA", tmp_path)
    from marjio.core.journal import Journal
    monkeypatch.setattr(srv, "journal",
                        Journal(tmp_path / "journal.jsonl"))
    monkeypatch.setattr(srv, "settings",
                        SettingsStore(tmp_path / "settings.json"))
    return TestClient(app)


class TestConditionsAPI:
    def test_empty_rules(self, client):
        r = client.get("/api/conditions")
        assert r.status_code == 200
        body = r.json()
        assert body["rules"] == [] and body["items"] == []

    def test_rules_items_shape_and_enabled(self, client):
        srv.settings.update("kosullar", {"rules": [
            {"metrik": "gpu_util", "op": ">", "deger": 90,
             "mesaj": "aşırı"},
            {"metrik": "ram_free_gb", "op": "<", "deger": 2,
             "enabled": False}]})
        body = client.get("/api/conditions").json()
        assert len(body["items"]) == 2
        it = body["items"][0]
        assert it["metrik"] == "gpu_util" and it["op"] == ">"
        assert it["deger"] == 90 and it["enabled"] is True
        assert "value" in it and "hit" in it and "last_fire" in it
        assert body["items"][1]["enabled"] is False


class TestConditionEval:
    def _snap99(self, *a, **k):
        return {"gpu": {"gpu_util_pct": 99}, "ram": {}}

    def test_disabled_rule_never_fires(self, client, monkeypatch):
        import marjio.server.scheduler as sched
        fired = []
        monkeypatch.setattr(srv.reminders, "notify",
                            lambda *a, **k: fired.append(a))
        monkeypatch.setattr(srv.llm, "status",
                            lambda: {"reachable": False})
        monkeypatch.setattr("marjio.core.telemetry.snapshot", self._snap99)
        sched._CONDITION_STATE.clear()
        sched._CONDITION_LAST.clear()
        srv.settings.update("kosullar", {"rules": [
            {"metrik": "gpu_util", "op": ">", "deger": 50,
             "enabled": False}]})
        sched._eval_condition_rules()
        assert not fired

    def test_rule_fires_once_and_records_last(self, client, monkeypatch):
        import marjio.server.scheduler as sched
        fired = []
        monkeypatch.setattr(srv.reminders, "notify",
                            lambda *a, **k: fired.append(a))
        monkeypatch.setattr(srv.llm, "status",
                            lambda: {"reachable": False})
        monkeypatch.setattr("marjio.core.telemetry.snapshot", self._snap99)
        sched._CONDITION_STATE.clear()
        sched._CONDITION_LAST.clear()
        srv.settings.update("kosullar", {"rules": [
            {"metrik": "gpu_util", "op": ">", "deger": 50,
             "mesaj": "sıcak"}]})
        sched._eval_condition_rules()
        sched._eval_condition_rules()   # false→true geçişi bir kez
        assert len(fired) == 1
        assert sched._CONDITION_LAST  # son ateşlenme kaydedildi


class TestJournalStatsBaseline:
    def test_baseline_block(self, client):
        srv.journal.append("system", "her şey yolunda")
        srv.journal.append("system", "bir hata oluştu error")
        r = client.get("/api/journal/stats?hours=1&baseline_hours=24")
        assert r.status_code == 200
        body = r.json()
        assert "baseline" in body
        assert body["baseline"]["hours"] == 24
        assert body["baseline"]["entries"] >= body["entries"]
        assert "entries_per_hour" in body["baseline"]

    def test_no_baseline_param(self, client):
        r = client.get("/api/journal/stats?hours=1")
        assert r.status_code == 200
        assert "baseline" not in r.json()
