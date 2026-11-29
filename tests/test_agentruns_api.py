"""agentruns endpoint testleri — sahte store + journal, gerçek veri yazılmaz.

Router henüz ana app'e bağlanmamış olabileceğinden testler kendi küçük
FastAPI uygulamasına router'ı dahil eder; parent bağlantısı yapıldıktan
sonra da aynı testler çalışmaya devam eder.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from marjio.server.routes import agentruns as mod


class FakeStore:
    """Bellekte çalışan, AgentRuns ile aynı arayüzlü depo."""

    def __init__(self, runs):
        self._data = {"runs": {k: dict(v) for k, v in runs.items()}}

    def get(self, rid):
        r = self._data["runs"].get(rid)
        return dict(r) if r else None

    def list(self, status=None, limit=50):
        items = list(self._data["runs"].values())
        if status:
            items = [r for r in items if r.get("status") == status]
        items.sort(key=lambda r: r.get("created_at") or 0, reverse=True)
        return [dict(r) for r in items[:limit]]

    def _load(self):
        return self._data

    def _save(self, data):
        self._data = data


class FakeJournal:
    def __init__(self):
        self.entries = []

    def append(self, kind, summary="", *, actor="marjio", data=None):
        self.entries.append({"kind": kind, "summary": summary,
                             "actor": actor, "data": data or {}})


BASE_RUNS = {
    "r1": {
        "id": "r1", "status": "running", "created_at": 3,
        "progress": [
            {"tool": "file_read", "out": "ok", "ts": 100.0},
            {"tool": "cmd", "out": "ls -la", "ts": 101.0},
        ],
    },
    "r2": {
        "id": "r2", "status": "done", "created_at": 1, "progress": [],
        "events": [
            {"kind": "file_change", "tool": "file_write",
             "data": {"changed_files": ["a.py"]}},
        ],
    },
    "r3": {"id": "r3", "status": "failed", "created_at": 2, "progress": []},
}


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(mod.router)
    store = FakeStore(BASE_RUNS)
    journal = FakeJournal()
    monkeypatch.setattr(mod, "get_store", lambda: store)
    monkeypatch.setattr(mod, "_get_journal", lambda: journal)
    monkeypatch.setattr(mod, "_STEP_FLAGS", {})
    client = TestClient(app)
    client.store = store
    client.journal = journal
    return client


class TestAgentRunsListAndDetail:
    def test_list_filter_and_limit(self, client):
        data = client.get("/api/agentruns").json()
        assert [r["id"] for r in data["runs"]] == ["r1", "r3", "r2"]
        done = client.get("/api/agentruns", params={"status": "done"}).json()
        assert [r["id"] for r in done["runs"]] == ["r2"]
        limited = client.get("/api/agentruns", params={"limit": 1}).json()
        assert len(limited["runs"]) == 1

    def test_detail_has_timeline_and_report(self, client):
        r = client.get("/api/agentruns/r2")
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == "r2"
        assert body["timeline"]["n"] == 1
        assert body["timeline"]["steps"][0]["label"] == "Dosya yazıldı"
        assert body["report"]["files"] == 1
        assert body["report"]["changed_files"] == ["a.py"]
        assert client.get("/api/agentruns/yok").status_code == 404

    def test_events_poll_done_flag(self, client):
        r = client.get("/api/agentruns/r1/events").json()
        assert r["status"] == "running"
        assert r["done"] is False
        assert len(r["steps"]) == 2
        assert r["steps"][0]["tool"] == "file_read"

        client.store._data["runs"]["r1"]["status"] = "done"
        r = client.get("/api/agentruns/r1/events").json()
        assert r["done"] is True
        assert r["status"] == "done"


class TestStepControl:
    def test_skip_sets_persisted_flag(self, client):
        r = client.post("/api/agentruns/r1/steps/0/skip")
        assert r.status_code == 200
        assert r.json()["step"]["skipped"] is True
        assert client.store._data["runs"]["r1"]["progress"][0]["skipped"] is True
        steps = client.get("/api/agentruns/r1/events").json()["steps"]
        assert steps[0]["skipped"] is True
        assert "skipped" not in steps[1]

    def test_cancel_sets_persisted_flag(self, client):
        r = client.post("/api/agentruns/r1/steps/1/cancel")
        assert r.status_code == 200
        assert r.json()["step"]["cancelled"] is True
        assert client.store._data["runs"]["r1"]["progress"][1]["cancelled"] is True

    @pytest.mark.parametrize("idx", [-1, 2, 99])
    def test_invalid_index_rejected(self, client, idx):
        assert client.post(f"/api/agentruns/r1/steps/{idx}/skip").status_code == 404
        assert client.post(f"/api/agentruns/r1/steps/{idx}/cancel").status_code == 404

    def test_unknown_run_rejected(self, client):
        assert client.post("/api/agentruns/yok/steps/0/skip").status_code == 404


class TestPlanUpdate:
    def test_replace_then_extend(self, client):
        r = client.put("/api/agentruns/r1/plan", json={"steps": ["A", "B"]})
        assert r.status_code == 200
        assert r.json()["plan"] == ["A", "B"]
        assert client.store._data["runs"]["r1"]["plan"] == ["A", "B"]

        r = client.put("/api/agentruns/r1/plan",
                       json={"steps": ["C"], "extend": True})
        assert r.json()["plan"] == ["A", "B", "C"]
        assert client.store._data["runs"]["r1"]["plan"] == ["A", "B", "C"]

    def test_unknown_run_rejected(self, client):
        assert client.put("/api/agentruns/yok/plan",
                          json={"steps": ["A"]}).status_code == 404


class TestFeedback:
    def test_feedback_journaled(self, client):
        r = client.post("/api/agentruns/r2/feedback",
                        json={"vote": "down", "detail": "eksik kaynak"})
        assert r.status_code == 200
        assert r.json() == {"ok": True}
        assert len(client.journal.entries) == 1
        entry = client.journal.entries[0]
        assert entry["kind"] == "feedback"
        assert entry["data"]["run_id"] == "r2"
        assert entry["data"]["vote"] == "down"
        assert entry["data"]["detail"] == "eksik kaynak"

    def test_invalid_vote_rejected(self, client):
        r = client.post("/api/agentruns/r2/feedback", json={"vote": "sideways"})
        assert r.status_code == 400
        assert client.journal.entries == []

    def test_unknown_run_rejected(self, client):
        assert client.post("/api/agentruns/yok/feedback",
                           json={"vote": "up"}).status_code == 404


class TestDeleteAndCleanup:
    def test_delete_single(self, client):
        r = client.delete("/api/agentruns/r2")
        assert r.status_code == 200 and r.json()["ok"]
        assert client.get("/api/agentruns/r2").status_code == 404
        assert client.delete("/api/agentruns/r2").status_code == 404

    def test_cleanup_requires_filter(self, client):
        r = client.post("/api/agentruns/cleanup", json={})
        assert r.status_code == 400

    def test_cleanup_by_status(self, client):
        r = client.post("/api/agentruns/cleanup",
                        json={"statuses": ["done", "failed"]})
        assert r.status_code == 200
        assert r.json()["removed"] == 2          # r2 + r3
        ids = [x["id"] for x in client.get("/api/agentruns").json()["runs"]]
        assert ids == ["r1"]                     # running korundu

    def test_cleanup_unknown_status_ignored(self, client):
        # Geçersiz status adı VALID_STATUS'ta yok → filtre boş → 400
        r = client.post("/api/agentruns/cleanup",
                        json={"statuses": ["yok-boyle"]})
        assert r.status_code == 400


class TestStats:
    def test_stats_summary(self, client):
        r = client.get("/api/agentruns/stats")
        assert r.status_code == 200
        s = r.json()
        assert s["total"] == 3
        assert s["by_status"]["running"] == 1
        assert s["by_status"]["done"] == 1
        assert s["running"] == 1
        # r2 done + r3 failed → closed=2, done=1 → %50
        assert s["success_rate"] == 50
        assert s["top_tools"][0][0] in ("file_read", "cmd")
        assert isinstance(s["recent_failures"], list)

    def test_stats_by_kind(self, client):
        client.store._data["runs"]["r2"]["kind"] = "team"
        client.store._data["runs"]["r3"]["kind"] = "swarm"
        s = client.get("/api/agentruns/stats").json()
        assert s["by_kind"] == {"chat": 1, "team": 1, "swarm": 1}


class TestKindFilter:
    def test_kind_filter(self, client):
        client.store._data["runs"]["r2"]["kind"] = "team"
        data = client.get("/api/agentruns",
                          params={"kind": "team"}).json()
        assert [r["id"] for r in data["runs"]] == ["r2"]
        # kind'siz kayıtlar "chat" sayılır
        data = client.get("/api/agentruns",
                          params={"kind": "chat"}).json()
        assert {r["id"] for r in data["runs"]} == {"r1", "r3"}


class TestDetailExtras:
    def test_est_chain_and_snapshot(self, client):
        client.store._data["runs"]["r2"]["resume_of"] = "r3"
        client.store._data["runs"]["r2"]["created_at"] = 50
        client.store._data["runs"]["r2"]["message"] = "merhaba dunya"
        client.store._data["runs"]["r2"]["model"] = "local-model.gguf"
        r = client.get("/api/agentruns/r2")
        assert r.status_code == 200
        body = r.json()
        assert body["est"]["tokens"] > 0
        assert body["est"]["cost_usd"] >= 0
        assert body["chain"]["prev"] == "r3"
        assert body["nearest_snapshot"] is None or \
            "name" in body["nearest_snapshot"]

    def test_chain_next(self, client):
        client.store._data["runs"]["r2"]["resume_of"] = "r3"
        body = client.get("/api/agentruns/r3").json()
        assert body["chain"]["next"] == ["r2"]
