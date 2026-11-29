"""Proje görevleri ve kokpit API testleri."""

import pytest
from fastapi.testclient import TestClient

from marjio.server.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    import marjio.server.app as srv
    from marjio.core.journal import Journal
    from marjio.core.memory import MemoryStore
    from marjio.core.models import ModelInventory
    from marjio.core.workspace import WorkspaceRegistry
    from marjio.core.tools import ToolLayer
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

    def test_files_total_beyond_50(self, client, project, tmp_path):
        root = tmp_path / "proje"
        for i in range(55):
            (root / f"f{i:02d}.txt").write_text("x", encoding="utf-8")
        c = client.get(
            f"/api/projects/{project['id']}/cockpit").json()
        assert c["files_total"] > 50        # iskelet + 55 dosya
        assert len(c["files"]) == 50        # ilk 50 gösterilir
        assert c["files_total"] > len(c["files"])

    def test_health_counts_tamamlandi(self, client, project):
        pid = project["id"]
        tid = client.post(f"/api/projects/{pid}/tasks",
                          json={"title": "x"}).json()["id"]
        client.post(f"/api/projects/{pid}/tasks/{tid}/status",
                    json={"status": "tamamlandi"})
        projs = client.get("/api/projects").json()["projects"]
        h = next(p["health"] for p in projs if p["id"] == pid)
        assert h["tasks_done"] == 1     # 'tamamlandi' sayılmalıydı

    def test_color_validation(self, client, project):
        pid = project["id"]
        r = client.patch(f"/api/projects/{pid}",
                         json={"color": "kirmizi;position:fixed"})
        assert r.status_code == 400
        r = client.patch(f"/api/projects/{pid}",
                         json={"color": "#a1b2c3"})
        assert r.status_code == 200
