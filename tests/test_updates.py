"""Faz Q / Q2 + Q8 — sürüm notları ve güncelleme kontrolü testleri.

Ağ/git kullanılmaz; docs ve data dizinleri tmp_path ile izole edilir.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jarviscore import __version__ as APP_VERSION
from jarviscore.core import migrations as m
from jarviscore.server.routes import releases


@pytest.fixture
def client(tmp_path: Path, monkeypatch) -> TestClient:
    docs = tmp_path / "docs-releases"
    docs.mkdir()
    (docs / "v2.0.md").write_text(
        "# JarvisCore 2.0 — Sürüm Notları\n\n"
        "**Tarih:** 2026-11-24\n\n"
        "Bağlam kontrolü, provenance, migrasyon ve tema stüdyosu.\n",
        encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(releases, "DOCS_DIR", docs)
    monkeypatch.setattr(releases, "DATA", data)
    monkeypatch.setattr(releases, "_git_latest", lambda: None)
    # app.DATA yamansa da aynı dizini görsün
    try:
        import jarviscore.server.app as srv
        monkeypatch.setattr(srv, "DATA", data)
    except Exception:
        pass
    app = FastAPI()
    app.include_router(releases.router)
    return TestClient(app)


def test_release_list_and_markdown(client: TestClient):
    items = client.get("/api/releases").json()
    assert isinstance(items, list)
    v2 = next(item for item in items if item["version"] == "v2.0")
    assert "2.0" in v2["title"]
    assert v2["date"] == "2026-11-24"
    assert v2["path"] == "/api/releases/v2.0"

    res = client.get("/api/releases/v2.0")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/markdown")
    assert "# JarvisCore 2.0" in res.text


def test_missing_release_and_traversal(client: TestClient):
    assert client.get("/api/releases/9.9").status_code == 404
    for attack in ("/api/releases/..%2f..%2fetc",
                   "/api/releases/%2e%2e%2f%2e%2e%2fetc%2fpasswd",
                   "/api/releases/..\\..\\etc"):
        res = client.get(attack)
        assert res.status_code in (400, 404), (attack, res.status_code)
        assert "root:" not in res.text


def test_update_check_prefers_latest_version_file(client: TestClient,
                                                   tmp_path: Path):
    data = tmp_path / "data"
    (data / "latest_version").write_text("9.1.0\n", encoding="utf-8")
    res = client.get("/api/update/check")
    assert res.status_code == 200
    body = res.json()
    assert body["version"] == APP_VERSION
    assert body["latest"] == "9.1.0"
    assert body["update_available"] is True
    assert body["changelog"] == "/api/releases/v2.0"
    assert body["schema_ok"] is True


def test_update_check_no_git_no_crash(client: TestClient, monkeypatch):
    def missing_git():
        raise FileNotFoundError("git yok")

    monkeypatch.setattr(releases, "_git_latest", missing_git)
    body = client.get("/api/update/check").json()
    assert body["latest"] == APP_VERSION
    assert body["update_available"] is False
    assert body["schema_ok"] is True


def test_update_check_git_tag(client: TestClient, monkeypatch):
    monkeypatch.setattr(releases, "_git_latest", lambda: "3.0.0")
    body = client.get("/api/update/check").json()
    assert body["latest"] == "3.0.0"
    assert body["update_available"] is True


def test_update_check_downgrade_warning(client: TestClient, tmp_path: Path):
    data = tmp_path / "data"
    (data / "schema_version").write_text(
        str(m.LATEST_VERSION + 5) + "\n", encoding="utf-8")
    body = client.get("/api/update/check").json()
    assert body["schema_ok"] is False
    assert "downgrade" in body["schema"]["reason"]


def test_release_seen_flag(client: TestClient, tmp_path: Path):
    res = client.post("/api/releases/seen", json={"version": "2.0"})
    assert res.status_code == 200
    assert res.json() == {"ok": True, "version": "2.0"}
    flag = tmp_path / "data" / "seen_release"
    assert flag.read_text(encoding="utf-8").strip() == "2.0"
    assert client.post("/api/releases/seen",
                       json={"version": "../../etc"}).status_code == 400
