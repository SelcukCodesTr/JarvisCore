"""Yetenekler penceresi denetim düzeltmeleri — regresyon testleri.

Kapsam:
- skills.observe: reddedilen key kara listesi + example_message ilk
  gözlemde sabitlenir
- tooldiscovery: pending aday TTL/budama
- custom-tools/run: onay jetonu zorunluluğu (istemci bayrağı yetmez)
- journal.append: data.domain SSE payload'ına taşınır
"""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import marjio.core.skills as skills


def _reset_skills(monkeypatch, tmp_path):
    monkeypatch.setattr(skills, "STORE",
                        tmp_path / "skill_candidates.json")


class TestSkillsRejected:
    def test_rejected_key_never_returns(self, monkeypatch, tmp_path):
        _reset_skills(monkeypatch, tmp_path)
        skills.observe("csv temizle", ["python_exec"])
        skills.observe("yine csv", ["python_exec"])
        rec = skills.list_skills(status="candidate")[0]
        skills.set_status(rec["id"], "rejected")
        # aynı desen tekrar gözlense bile yeni kayıt AÇILMAZ
        assert skills.observe("üçüncü csv", ["python_exec"]) is None
        assert len(skills.list_skills()) == 1
        assert skills.list_skills()[0]["status"] == "rejected"

    def test_restore_watching_resumes(self, monkeypatch, tmp_path):
        _reset_skills(monkeypatch, tmp_path)
        skills.observe("a", ["git"])
        skills.observe("b", ["git"])
        rec = skills.list_skills(status="candidate")[0]
        skills.set_status(rec["id"], "rejected")
        skills.set_status(rec["id"], "watching")
        # geri alınan desen normal akışa döner
        skills.observe("c", ["git"])
        assert skills.list_skills(status="candidate")

    def test_example_message_first_observation(
            self, monkeypatch, tmp_path):
        _reset_skills(monkeypatch, tmp_path)
        skills.observe("İLK istek", ["git"])
        skills.observe("SON istek", ["git"])
        rec = skills.list_skills()[0]
        assert rec["example_message"] == "İLK istek"


class TestPendingPrune:
    def test_old_pending_dropped(self, monkeypatch, tmp_path):
        import marjio.core.tooldiscovery as td
        monkeypatch.setattr(td, "STORE",
                            tmp_path / "tool_candidates.json")
        old = td.add_package("eski-paket", "pkg", "", "", "")
        # created_at'i 40 gün öncesine çek
        items = td._load()
        for c in items:
            if c["id"] == old["id"]:
                c["created_at"] = time.time() - 40 * 86400
        td._save(items)
        listed = td.list_candidates()
        assert not any(c["id"] == old["id"] for c in listed)
        # reddedilmiş eski kayıt korunur (tarihçe)
        c2 = td.add_package("yeni-paket", "pkg", "", "", "")
        td.decide(c2["id"], False)
        items = td._load()
        for c in items:
            if c["id"] == c2["id"]:
                c["created_at"] = time.time() - 40 * 86400
        td._save(items)
        assert any(c["id"] == c2["id"]
                   for c in td.list_candidates())

    def test_pending_cap(self, monkeypatch, tmp_path):
        import marjio.core.tooldiscovery as td
        monkeypatch.setattr(td, "STORE",
                            tmp_path / "tool_candidates.json")
        for i in range(td._PENDING_MAX + 5):
            td.add_package(f"paket-{i:03d}", "pkg", "", "", "")
        listed = [c for c in td.list_candidates()
                  if c.get("status") == "pending"]
        assert len(listed) == td._PENDING_MAX
        # en yeniden 200 tutulur — paket-004 en eski, düşmeli
        assert not any(c["name"] == "paket-004" for c in listed)
        assert any(c["name"] == f"paket-{td._PENDING_MAX + 4:03d}"
                   for c in listed)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from marjio.core.journal import Journal
    from marjio.server import app as srv
    j = Journal(tmp_path / "journal.jsonl")
    monkeypatch.setattr(srv, "journal", j)
    monkeypatch.setattr(srv.tools, "journal", j)
    monkeypatch.setattr(srv.quarantine, "journal", j)
    from marjio.core.reminders import ReminderStore
    monkeypatch.setattr(srv, "reminders",
                        ReminderStore(tmp_path / "reminders.json"))
    import marjio.core.customtools as ct
    monkeypatch.setattr(ct, "STORE", tmp_path / "ct.json")
    return __import__("fastapi.testclient", fromlist=["TestClient"]) \
        .TestClient(srv.app)


class TestCustomToolApproval:
    def _mk(self, client):
        r = client.post("/api/custom-tools",
                        json={"name": "t", "command": "echo {args}"})
        assert r.status_code == 200
        return r.json()["tool"]["id"]

    def test_run_without_token_not_approved(self, client, monkeypatch):
        from marjio.server import app as srv
        tid = self._mk(client)
        seen = {}
        orig = srv.tools.run_command
        def spy(cmd, **kw):
            seen["approved"] = kw.get("approved")
            return orig(cmd, **kw)
        monkeypatch.setattr(srv.tools, "run_command", spy)
        # approved=true ama jetonsuz → onay düşürülmeli
        client.post(f"/api/custom-tools/{tid}/run",
                    json={"args": "", "approved": True})
        assert seen.get("approved") is False

    def test_approve_then_run_with_token(self, client, monkeypatch):
        from marjio.server import app as srv
        tid = self._mk(client)
        ap = client.post(f"/api/custom-tools/{tid}/approve",
                         json={"args": ""})
        assert ap.status_code in (200, 403)
        body = ap.json()
        token = body.get("approval_token")
        seen = {}
        orig = srv.tools.run_command
        def spy(cmd, **kw):
            seen["approved"] = kw.get("approved")
            return orig(cmd, **kw)
        monkeypatch.setattr(srv.tools, "run_command", spy)
        client.post(f"/api/custom-tools/{tid}/run",
                    json={"args": "", "approved": bool(token),
                          "approval_token": token})
        # jeton varsa onaylı geçer; politika onay istemediyse
        # token None döner ve approved=False kalır — her iki durumda
        # da onay jetonsuz asla True olmaz
        if token:
            assert seen.get("approved") is True
        else:
            assert seen.get("approved") is False


class TestMCPCached:
    """Envanter uçları MCP spawn/refresh ödemesin — cache'ten okur."""

    def test_cached_tools_no_spawn(self, monkeypatch, tmp_path):
        from marjio.core.mcp import MCPManager
        m = MCPManager.__new__(MCPManager)
        m.path = tmp_path / "mcp.json"
        m._conns = {}
        m._probes = {}
        m._load = lambda: [{"id": "s1", "name": "S", "enabled": True,
                            "command": "x", "args": [],
                            "tool_count": 7}]
        assert m.tool_count_cached() == 7
        assert m.cached_tools() == []   # conn yok → araç listesi boş

    def test_cached_tools_from_live_conn(self, monkeypatch, tmp_path):
        from marjio.core.mcp import MCPManager
        m = MCPManager.__new__(MCPManager)
        m.path = tmp_path / "mcp.json"

        class _C:
            tools = [{"name": "t1", "description": "d"}]
        m._conns = {"s1": _C()}
        m._probes = {}
        m._load = lambda: [{"id": "s1", "name": "S", "enabled": True,
                            "command": "x", "args": []}]
        tools = m.cached_tools()
        assert tools[0]["name"] == "t1" and tools[0]["server"] == "s1"
        assert m.tool_count_cached() == 1


class TestJournalDomain:
    def test_domain_published(self, tmp_path, monkeypatch):
        import json as _json
        from marjio.core import events
        from marjio.core.journal import Journal
        q = events.subscribe()
        try:
            j = Journal(tmp_path / "j.jsonl")
            j.append("system", "test", data={"domain": "yetenekler"})
            j.append("system", "test2")
            d1 = _json.loads(q.get_nowait())["data"]
            d2 = _json.loads(q.get_nowait())["data"]
        finally:
            events.unsubscribe(q)
        assert d1["domain"] == "yetenekler"
        assert d2["domain"] is None
