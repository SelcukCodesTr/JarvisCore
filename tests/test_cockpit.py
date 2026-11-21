"""Proje görevleri ve kokpit API testleri."""

import pytest
from fastapi.testclient import TestClient

from jarviscore.server.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    import jarviscore.server.app as srv
    from jarviscore.core.journal import Journal
    from jarviscore.core.memory import MemoryStore
    from jarviscore.core.models import ModelInventory
    from jarviscore.core.workspace import WorkspaceRegistry
    from jarviscore.core.tools import ToolLayer
    monkeypatch.setattr(srv, "DATA", tmp_path)
    srv.journal = Journal(tmp_path / "journal.jsonl")
    srv.memory = MemoryStore(tmp_path / "memory.json")
    srv.workspaces = WorkspaceRegistry(tmp_path / "workspaces.json")
    srv.models = ModelInventory(tmp_path / "models.json")
    srv.tools = ToolLayer(srv.engine, srv.journal)
    return TestClient(app)


@pytest.fixture
def project(client, tmp_path):
    d = tmp_path / "proje"
    d.mkdir()
    (d / "app.py").write_text("print('merhaba')", encoding="utf-8")
    r = client.post("/api/projects", json={
        "name": "Deneme", "root_path": str(d)})
    assert r.status_code == 200
    return r.json()


class TestTasks:
    def test_task_lifecycle(self, client, project):
        pid = project["id"]
        r = client.post(f"/api/projects/{pid}/tasks", json={
            "title": "İlk görev", "priority": "yuksek"})
        assert r.status_code == 200
        tid = r.json()["id"]

        tasks = client.get(f"/api/projects/{pid}/tasks").json()["tasks"]
        # 3 başlangıç görevi + eklenen = 4
        assert len(tasks) == 4
        mine = [t for t in tasks if t["id"] == tid][0]
        assert mine["status"] == "acik"

        r = client.post(f"/api/projects/{pid}/tasks/{tid}/status",
                        json={"status": "tamamlandi"})
        assert r.status_code == 200
        tasks = client.get(f"/api/projects/{pid}/tasks").json()["tasks"]
        assert [t for t in tasks if t["id"] == tid][0]["status"] == "tamamlandi"

        assert client.delete(f"/api/projects/{pid}/tasks/{tid}").status_code == 200
        tasks = client.get(f"/api/projects/{pid}/tasks").json()["tasks"]
        assert all(t["id"] != tid for t in tasks)

    def test_invalid_status(self, client, project):
        pid = project["id"]
        tid = client.post(f"/api/projects/{pid}/tasks",
                          json={"title": "x"}).json()["id"]
        r = client.post(f"/api/projects/{pid}/tasks/{tid}/status",
                        json={"status": "bozuk"})
        assert r.status_code == 400


class TestCockpit:
    def test_cockpit_shape(self, client, project):
        pid = project["id"]
        client.post(f"/api/projects/{pid}/tasks", json={"title": "g1"})
        client.post("/api/chat", json={
            "message": "merhaba", "project_id": pid})
        r = client.get(f"/api/projects/{pid}/cockpit")
        assert r.status_code == 200
        c = r.json()
        assert c["project"]["id"] == pid
        assert c["location"]["class"] == "normal"
        assert c["tasks"]["open"] == 4  # 3 başlangıç + 1 eklenen
        assert any(f["name"] == "app.py" for f in c["files"])
        assert len(c["memory"]) >= 1

    def test_cockpit_404(self, client):
        assert client.get("/api/projects/yok/cockpit").status_code == 404
