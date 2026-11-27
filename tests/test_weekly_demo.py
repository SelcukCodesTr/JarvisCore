"""Haftalık özet (/hafta + /api/weekly-report) ve demo modu testleri."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import marjio.server.app as srv  # noqa: F401 — bootstrap
from marjio.core import demo
from marjio.server import replies


class TestWeeklyReport:
    def test_produces_markdown_and_file(self, monkeypatch, tmp_path):
        monkeypatch.setattr(replies, "DATA", tmp_path)
        res = replies._weekly_report()
        assert res["backend"] == "orchestrator"
        md = res["reply"]
        assert "Haftalık Özet" in md and "Aktivite" in md
        assert list((tmp_path / "reports").glob("haftalik-*.md"))

    def test_survives_empty_journal(self):
        res = replies._weekly_report()
        assert "Haftalık Özet" in res["reply"]

    def test_endpoint(self):
        c = TestClient(srv.app)
        r = c.get("/api/weekly-report")
        assert r.status_code == 200
        assert "Haftalık Özet" in r.json()["reply"]

    def test_slash_registered(self):
        from marjio.server.routes.chat import _impl
        assert "/hafta" in _impl.SLASH_COMMANDS


class TestDemo:
    def test_status_shape(self, monkeypatch, tmp_path):
        monkeypatch.setattr(demo, "DATA", tmp_path)
        monkeypatch.setattr(demo, "STATE_FILE", tmp_path / "s.json")
        st = demo.status()
        assert not st["running"] and st["total"] == len(demo.DEMO_STEPS)
        assert all("prompt" not in s for s in st["steps"])

    def test_start_creates_conv_and_job(self, monkeypatch, tmp_path):
        monkeypatch.setattr(demo, "DATA", tmp_path)
        monkeypatch.setattr(demo, "STATE_FILE", tmp_path / "s.json")
        convs = []

        class _C:
            @staticmethod
            def create(title=""):
                convs.append(title)
                return {"id": "conv-demo-1"}

        started = []
        monkeypatch.setattr(srv, "conversations", _C())
        import marjio.core.jobs as jobs
        monkeypatch.setattr(jobs, "start",
                            lambda *a, **kw: started.append(a) or "j1")
        res = demo.start()
        assert res["ok"] and res["conversation_id"] == "conv-demo-1"
        assert started  # jobs.start çağrıldı

    def test_double_start_returns_existing(self, monkeypatch, tmp_path):
        monkeypatch.setattr(demo, "DATA", tmp_path)
        monkeypatch.setattr(demo, "STATE_FILE", tmp_path / "s.json")
        demo._write_state({"running": True, "step": 1,
                           "conversation_id": "c9"})
        res = demo.start()
        assert res.get("already") and res["conversation_id"] == "c9"

    def test_endpoints(self, monkeypatch):
        monkeypatch.setattr(demo, "start",
                            lambda: {"ok": True,
                                     "conversation_id": "cx"})
        c = TestClient(srv.app)
        assert c.get("/api/demo").status_code == 200
        r = c.post("/api/demo/run")
        assert r.status_code == 200 and r.json().get("ok")
