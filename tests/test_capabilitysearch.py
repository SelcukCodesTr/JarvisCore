"""Birleşik yetenek araması + tek-tık kurulum testleri.

Ağ çağrıları (_github_get) sahte yanıtlarla beslenir — gerçek
GitHub/npm/MCP registry'ye çıkılmaz. Kurulum thread'i de
monkeypatch ile no-op'a çevrilir; diske yan etki yok.
"""
import json

import pytest
from fastapi.testclient import TestClient

from jarviscore.core import capabilitysearch, tooldiscovery
from jarviscore.server.app import app


# ---------- birim: _mark / _installed_marks ----------

class TestInstalledMarks:
    def test_skill_pack_source_match(self, monkeypatch):
        marks = {"packs": [{"name": "my-pack",
                            "source": "owner/repo"}],
                 "mcp": {"my-mcp"}, "cand": {}}
        it = {"name": "owner/repo"}
        capabilitysearch._mark(it, "skill", marks)
        assert it["installed"] is True
        assert it["pack_name"] == "my-pack"

    def test_skill_no_match(self):
        marks = {"packs": [{"name": "x", "source": "a/b"}],
                 "mcp": set(), "cand": {}}
        it = {"name": "owner/other"}
        capabilitysearch._mark(it, "skill", marks)
        assert "installed" not in it

    def test_mcp_name_match(self):
        marks = {"packs": [], "mcp": {"filesystem"}, "cand": {}}
        it = {"name": "Filesystem"}
        capabilitysearch._mark(it, "mcp", marks)
        assert it["installed"] is True

    def test_candidate_status(self):
        marks = {"packs": [], "mcp": set(),
                 "cand": {"owner/repo": {"status": "approved",
                                         "installed": True}}}
        it = {"name": "owner/repo"}
        capabilitysearch._mark(it, "repo", marks)
        assert it["installed"] is True
        assert it["candidate_status"] == "approved"


# ---------- search(): sahte ağ ----------

def _fake_github_get(url):
    """URL'e göre minimal ama gerçekçi yanıtlar — (bytes, hata) döner."""
    if "search/repositories" in url:
        return json.dumps({"items": [{
            "id": 1, "full_name": "owner/cool-tool",
            "description": "cli tool for pdf files",
            "html_url": "https://github.com/owner/cool-tool",
            "stargazers_count": 42, "language": "Python",
            "default_branch": "main",
            "pushed_at": "2026-01-01T00:00:00Z",
        }]}).encode(), None
    if "/git/trees/" in url:
        return json.dumps({"tree": [
            {"type": "blob", "path": "skills/pdf/SKILL.md"},
            {"type": "blob", "path": "README.md"},
        ]}).encode(), None
    if "registry.modelcontextprotocol.io" in url:
        return json.dumps({"servers": [{
            "server": {"name": "io.test/pdf-mcp",
                       "description": "pdf mcp",
                       "version": "1.0.0",
                       "packages": [{"registryType": "npm",
                                     "identifier": "@test/pdf-mcp"}]},
        }]}).encode(), None
    if "registry.npmjs.org" in url:
        return json.dumps({"objects": [{
            "package": {"name": "pdf-lib",
                        "description": "PDF library",
                        "keywords": ["pdf"]},
        }]}).encode(), None
    return None, "yok"


class TestCapabilitySearch:
    def test_groups_and_marks(self, monkeypatch):
        monkeypatch.setattr(capabilitysearch, "_github_get",
                            _fake_github_get)
        d = capabilitysearch.search("pdf")
        assert d["query"] == "pdf"
        g = d["groups"]
        assert "skill" in g and g["skill"][0]["kind"] == "SKILL.md"
        assert g["skill"][0]["ref"].startswith("github:owner/cool-tool@")
        assert "mcp" in g and "pdf-mcp" in g["mcp"][0]["name"]
        assert any(p["name"] == "pdf-lib" for p in g["package"])
        assert "repo" in g
        # repo adayı skill de içerir — skill grubunda da olmalı
        assert any(r["name"] == "owner/cool-tool" for r in g["repo"])

    def test_empty_query(self):
        d = capabilitysearch.search("  ")
        assert d["groups"] == {} and d["errors"] == {}

    def test_github_down(self, monkeypatch):
        monkeypatch.setattr(capabilitysearch, "_github_get",
                            lambda url: (None, "limit"))
        d = capabilitysearch.search("pdf")
        assert d["groups"] == {}

    def test_add_package_and_repo_marks(self, monkeypatch, tmp_path):
        monkeypatch.setattr(tooldiscovery, "STORE",
                            tmp_path / "cand.json")
        c = tooldiscovery.add_package("pdf-lib", "npm",
                                      "PDF library", "u", "npm i pdf-lib")
        assert c["id"] == "npm-pdf-lib"
        # aday artık 'pending' — installed False ama candidate_status var
        marks = capabilitysearch._installed_marks()
        assert "npm-pdf-lib" not in marks["cand"]  # isimle eşleşir
        # isim eşleşmesi: 'pdf-lib' candidate name
        assert "pdf-lib" in marks["cand"]


# ---------- endpoint: /api/capability/install ----------

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("jarviscore.server.app.DATA", tmp_path)
    import jarviscore.server.app as srv
    from jarviscore.core.journal import Journal
    from jarviscore.core.reminders import ReminderStore
    j = Journal(tmp_path / "journal.jsonl")
    monkeypatch.setattr(srv, "journal", j)
    monkeypatch.setattr(srv, "reminders",
                        ReminderStore(tmp_path / "reminders.json"))
    from jarviscore.core import tooldiscovery as _td
    from jarviscore.core import customtools, skillpacks
    from jarviscore.core.mcp import mcp as _mcp
    monkeypatch.setattr(_td, "STORE", tmp_path / "cands.json")
    monkeypatch.setattr(customtools, "STORE", tmp_path / "ct.json")
    pk = tmp_path / "skillpacks"
    pk.mkdir()
    monkeypatch.setattr(skillpacks, "PACKS_DIR", pk)
    skillpacks.list_packs(refresh=True)
    monkeypatch.setattr(_mcp, "path", tmp_path / "mcp.json")
    # kurulum thread'ini no-op yap — gerçek pipx/npx çağrılmaz
    import jarviscore.server.routes.discovery as disc
    monkeypatch.setattr(disc, "_install_candidate",
                        lambda c: None)
    # runtime-kurulum thread'i de no-op — gerçek winget çağrılmaz
    monkeypatch.setattr(disc, "_install_with_runtime",
                        lambda c, rt: None)
    return TestClient(app)


class TestCapabilityInstall:
    def test_bad_type(self, client):
        r = client.post("/api/capability/install",
                        json={"type": "xyz", "item": {}})
        assert r.status_code == 400

    def test_skill_missing_ref(self, client):
        r = client.post("/api/capability/install",
                        json={"type": "skill", "item": {}})
        assert r.status_code == 400

    def test_mcp_remote_rejected(self, client):
        r = client.post("/api/capability/install", json={
            "type": "mcp",
            "item": {"name": "x", "install_hint": "",
                     "remote_url": "https://x/mcp"}})
        assert r.status_code == 400

    def test_mcp_npx_added(self, client):
        r = client.post("/api/capability/install", json={
            "type": "mcp",
            "item": {"name": "test-mcp", "install_hint": "npx -y @t/mcp"}})
        assert r.status_code == 200
        assert r.json()["installed"] is True

    def test_package_npm_no_node(self, client, monkeypatch):
        # Node eksikken npm paketi → winget ile Node kurulur, sonra
        # aday arka planda kurulur ("Node kur ya da PyPI'ye bak" yok).
        monkeypatch.setattr("shutil.which", lambda c: None)
        r = client.post("/api/capability/install", json={
            "type": "package",
            "item": {"name": "cowsay", "ecosystem": "npm",
                     "install_hint": "npm install cowsay"}})
        assert r.status_code == 200
        assert r.json()["installing"] is True

    def test_repo_add_and_install(self, client, monkeypatch):
        # gerçek add_repo çalışsın — sadece GitHub API'si sahte
        monkeypatch.setattr(tooldiscovery, "_get", lambda url, timeout=20: (
            json.dumps({"id": 9, "name": "r", "full_name": "o/r",
                        "description": "tool", "html_url":
                        "https://github.com/o/r",
                        "stargazers_count": 1, "language": "Python",
                        "pushed_at": ""}).encode()
            if "/repos/" in url else None))
        r = client.post("/api/capability/install",
                        json={"type": "repo", "item": {"name": "o/r"}})
        assert r.status_code == 200
        assert r.json()["installing"] is True
        # aday onaylandı
        cands = tooldiscovery.list_candidates()
        assert cands[0]["status"] == "approved"

    def test_rejected_candidate_blocked(self, client, monkeypatch):
        fake = {"id": "gh-8", "source": "github", "name": "o/r2",
                "description": "", "url": "", "stars": 0,
                "language": "", "pushed_at": "", "install_hint": "",
                "score": 0, "status": "rejected", "created_at": 0.0,
                "query": "x"}
        monkeypatch.setattr(tooldiscovery, "add_repo",
                            lambda fn: dict(fake))
        r = client.post("/api/capability/install",
                        json={"type": "repo", "item": {"name": "o/r2"}})
        assert r.status_code == 400
