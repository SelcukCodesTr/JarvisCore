"""API endpoint kapsam testleri — veri yazan uçlar izole depolarla.

client fixture'ı test_server'dakine ek olarak reminders, task_queue,
conversations, persona, customtools ve skillpacks depolarını da
tmp_path'e bağlar — gerçek data/ dosyalarına yazılmaz.
"""
import pytest
from fastapi.testclient import TestClient

from jarviscore.server.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("jarviscore.server.app.DATA", tmp_path)
    import jarviscore.server.app as srv
    from jarviscore.core.journal import Journal
    from jarviscore.core.memory import MemoryStore
    from jarviscore.core.models import ModelInventory
    from jarviscore.core.workspace import WorkspaceRegistry
    from jarviscore.core.conversations import ConversationStore
    from jarviscore.core.reminders import ReminderStore
    from jarviscore.core.taskqueue import TaskQueue
    from jarviscore.core.persona import PersonaStore
    # monkeypatch.setattr kullan — test sonrası srv.* eski haline döner
    # (doğrudan atama diğer test dosyalarını kirletir)
    monkeypatch.setattr(srv, "journal",
                        Journal(tmp_path / "journal.jsonl"))
    monkeypatch.setattr(srv, "memory",
                        MemoryStore(tmp_path / "memory.json"))
    monkeypatch.setattr(srv, "workspaces",
                        WorkspaceRegistry(tmp_path / "workspaces.json"))
    monkeypatch.setattr(srv, "models",
                        ModelInventory(tmp_path / "models.json"))
    monkeypatch.setattr(srv, "conversations",
                        ConversationStore(tmp_path / "convs.json"))
    monkeypatch.setattr(srv, "reminders",
                        ReminderStore(tmp_path / "reminders.json"))
    monkeypatch.setattr(srv, "task_queue",
                        TaskQueue(tmp_path / "tasks.json"))
    monkeypatch.setattr(srv, "persona",
                        PersonaStore(tmp_path / "persona.json"))

    from jarviscore.core import customtools, skills, skillpacks
    monkeypatch.setattr(customtools, "STORE", tmp_path / "ct.json")
    monkeypatch.setattr(skills, "STORE", tmp_path / "skills.json")
    pk = tmp_path / "skillpacks"
    pk.mkdir()
    monkeypatch.setattr(skillpacks, "PACKS_DIR", pk)
    skillpacks.list_packs(refresh=True)

    class _Dead:
        def status(self):
            return {"reachable": False, "running": False}

        def chat(self, *a, **k):
            return {"ok": False, "error": "test-stub"}

        def ensure_model(self, *a, **k):
            return {"ok": False, "error": "test-stub"}

        def ensure_running(self, *a, **k):
            return {"ok": False, "error": "test-stub"}

        def unload(self, *a, **k):
            return {"ok": False}

        def warmup(self, *a, **k):
            return {"ok": False}

        def list_models(self):
            return []

        def stop(self):
            return {"ok": True, "stopped": False}

    monkeypatch.setattr(srv, "llm", _Dead())
    monkeypatch.setattr(srv, "ollama", _Dead())
    return TestClient(app)


class TestRemindersAPI:
    def test_crud_cycle(self, client):
        r = client.post("/api/reminders", json={
            "text": "su iç", "type": "daily", "time": "08:00"})
        assert r.status_code == 200
        rid = r.json()["reminder"]["id"]
        lst = client.get("/api/reminders").json()["reminders"]
        assert any(x["id"] == rid for x in lst)
        assert client.post(f"/api/reminders/{rid}/toggle",
                           params={"enabled": False}).status_code == 200
        assert client.delete(f"/api/reminders/{rid}").status_code == 200
        assert client.delete(f"/api/reminders/{rid}").status_code == 404

    def test_invalid_special_rejected(self, client):
        r = client.post("/api/reminders", json={
            "text": "x", "type": "special", "special": "olmayan-gun-9x"})
        assert r.status_code == 400

    def test_weather_flag(self, client):
        r = client.post("/api/reminders", json={
            "text": "hava", "type": "weather"})
        assert r.status_code == 200
        rid = r.json()["reminder"]["id"]
        rem = next(x for x in client.get("/api/reminders").json()["reminders"]
                   if x["id"] == rid)
        assert rem["schedule"].get("weather") is True


class TestTasksAPI:
    def test_enqueue_list_cancel(self, client):
        r = client.post("/api/tasks", json={"kind": "note",
                                            "payload": {"text": "not"}})
        assert r.status_code == 200
        tid = r.json()["id"]
        items = client.get("/api/tasks").json()["items"]
        assert any(t["id"] == tid for t in items)
        assert client.post(f"/api/tasks/{tid}/cancel").status_code == 200
        assert client.post("/api/tasks/none/cancel").status_code == 404

    def test_unsupported_kind_rejected(self, client):
        r = client.post("/api/tasks", json={"kind": "shell"})
        assert r.status_code == 400
        assert client.post("/api/tasks", json={}).status_code == 400


class TestCustomToolsAPI:
    def test_add_toggle_delete(self, client):
        r = client.post("/api/custom-tools", json={
            "name": "echo-test", "command": "echo hello {args}"})
        assert r.status_code == 200
        tid = r.json()["tool"]["id"]
        items = client.get("/api/custom-tools").json()["items"]
        assert any(t["id"] == tid for t in items)
        assert client.post(f"/api/custom-tools/{tid}/toggle",
                           json={"enabled": False}).status_code == 200
        assert client.delete(f"/api/custom-tools/{tid}").status_code == 200
        assert client.delete(f"/api/custom-tools/{tid}").status_code == 404

    def test_add_rejects_empty(self, client):
        assert client.post("/api/custom-tools",
                           json={"name": "", "command": ""}).status_code == 400


class TestProjectsAPI:
    def test_crud(self, client, tmp_path):
        root = tmp_path / "proj"
        root.mkdir()
        r = client.post("/api/projects", json={
            "name": "Deneme", "root_path": str(root)})
        assert r.status_code == 200
        pid = r.json()["id"]
        projs = client.get("/api/projects").json()["projects"]
        assert any(p["id"] == pid for p in projs)
        r = client.patch(f"/api/projects/{pid}",
                         json={"name": "Yeni Ad"})
        assert r.status_code == 200
        assert client.delete(f"/api/projects/{pid}").status_code == 200


class TestReadOnlyEndpoints:
    @pytest.mark.parametrize("path", [
        "/api/journal?limit=5", "/api/notifications", "/api/activity",
        "/api/telemetry", "/api/capabilities", "/api/models",
        "/api/pending", "/api/quarantine", "/api/mcp", "/api/routing",
        "/api/watch", "/api/clipboard", "/api/gpu", "/api/brief",
        "/api/media/status", "/api/conversations", "/api/skills",
        "/api/skillpacks", "/api/custom-tools", "/api/tasks",
        "/api/reminders", "/api/projects", "/api/policy/mode",
        "/api/settings", "/api/self-improve", "/api/proactive",
    ])
    def test_get_200(self, client, path):
        r = client.get(path)
        assert r.status_code == 200, f"{path} -> {r.status_code}"


class TestPolicyAPI:
    def test_evaluate_decision(self, client):
        r = client.post("/api/policy/evaluate", json={
            "type": "read_local", "path": "C:\\tmp\\x.txt"})
        assert r.status_code == 200
        d = r.json()
        assert "decision" in d or "allowed" in d or "verdict" in d \
            or "effect" in d

    def test_evaluate_invalid_type(self, client):
        r = client.post("/api/policy/evaluate", json={"type": "hack"})
        assert r.status_code == 400


class TestSettingsAPI:
    def test_get_and_put_roundtrip(self, client):
        r = client.get("/api/settings")
        assert r.status_code == 200
        groups = r.json().get("values", r.json())
        assert "chat" in groups or "ui" in groups
        r = client.put("/api/settings/chat", json={"review_pass": False})
        assert r.status_code == 200
        assert client.put("/api/settings/yok-boyle-grup",
                          json={"x": 1}).status_code in (400, 404)


class TestSkillpacksAPI:
    def test_install_invalid_rejected(self, client, tmp_path):
        r = client.post("/api/skillpacks/install",
                        json={"path": str(tmp_path / "yok")})
        assert r.status_code in (400, 404)

    def test_install_list_delete(self, client, tmp_path):
        d = tmp_path / "paket"
        d.mkdir()
        (d / "SKILL.md").write_text(
            "---\nname: test-paket\ndescription: test\n"
            "triggers: deneme\n---\nicerik", encoding="utf-8")
        r = client.post("/api/skillpacks/install",
                        json={"path": str(d / "SKILL.md")})
        assert r.status_code == 200
        packs = client.get("/api/skillpacks").json()["packs"]
        assert any(p["name"] == "test-paket" for p in packs)
        assert client.delete("/api/skillpacks/test-paket").status_code == 200
        assert client.delete("/api/skillpacks/test-paket").status_code in (
            200, 404)


class TestFSAPI:
    def test_list_and_read(self, client):
        r = client.get("/api/fs/list", params={"path": "."})
        assert r.status_code == 200
        r = client.get("/api/fs/read", params={"path": "README.md"})
        assert r.status_code in (200, 404)

    def test_preview_missing(self, client):
        r = client.get("/api/preview", params={"path": "yok/9x.txt"})
        assert r.status_code in (400, 404)


class TestMiscAPI:
    def test_feedback(self, client):
        r = client.post("/api/feedback", json={"text": "güzel", "detail": "t"})
        assert r.status_code == 200
        kinds = [e["kind"] for e in
                 client.get("/api/journal?limit=10").json()["entries"]]
        assert "feedback" in kinds

    def test_notifications_read(self, client):
        r = client.post("/api/notifications/read", json={})
        assert r.status_code in (200, 400, 422)

    def test_archive_search(self, client):
        r = client.get("/api/archive/search", params={"q": "test"})
        assert r.status_code == 200
