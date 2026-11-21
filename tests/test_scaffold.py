"""Proje iskele (scaffold) testleri — diskte gerçek yapı oluşmalı."""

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


class TestScaffold:
    def test_project_creates_real_files(self, client, tmp_path):
        root = tmp_path / "yeni-proje"
        r = client.post("/api/projects", json={
            "name": "TestProje", "root_path": str(root),
            "description": "bir deneme"})
        assert r.status_code == 200
        data = r.json()
        assert data["scaffold"]["errors"] == []

        # Diskte gerçek dosyalar var mı?
        assert (root / "README.md").is_file()
        assert (root / ".gitignore").is_file()
        assert (root / "src").is_dir()
        assert (root / "tests").is_dir()
        assert (root / "docs").is_dir()
        assert "TestProje" in (root / "README.md").read_text(encoding="utf-8")

        # Başlangıç görevleri eklendi mi?
        tasks = client.get(f"/api/projects/{data['id']}/tasks").json()["tasks"]
        assert len(tasks) == 3
        assert all(t["status"] == "acik" for t in tasks)

    def test_existing_dir_reused(self, client, tmp_path):
        root = tmp_path / "var-olan"
        root.mkdir()
        (root / "eski.txt").write_text("korunur", encoding="utf-8")
        r = client.post("/api/projects", json={
            "name": "VarOlan", "root_path": str(root)})
        assert r.status_code == 200
        # Mevcut dosya silinmedi
        assert (root / "eski.txt").read_text(encoding="utf-8") == "korunur"
        assert (root / "README.md").is_file()

    def test_scaffold_journaled(self, client, tmp_path):
        root = tmp_path / "jp"
        client.post("/api/projects", json={
            "name": "J", "root_path": str(root)})
        entries = client.get("/api/journal").json()["entries"]
        kinds = [e["kind"] for e in entries]
        assert "file_change" in kinds  # scaffold yazımları günlükte
