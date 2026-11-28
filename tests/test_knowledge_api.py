"""knowledge endpoint testleri — ingest/search/docs/delete akışı.

Route'lar `_srv` üzerinden app store'larına erişir; testte check_read
her zaman izin verir, journal sahte, ingest/vectormem bellek içinde
kalır (gerçek data/ yazılmaz).
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import marjio.server.app as srv
from marjio.core import ingest, vectormem
from marjio.server.routes import knowledge as kn


class _FakeTools:
    def check_read(self, path, approved=False):
        return None  # her okuma serbest


class _FakeJournal:
    def __init__(self):
        self.entries = []

    def append(self, kind, text, data=None):
        self.entries.append((kind, text))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "tools", _FakeTools())
    monkeypatch.setattr(srv, "journal", _FakeJournal())
    monkeypatch.setattr(ingest, "DOCS_FILE", tmp_path / "docs.json")
    calls = {"index": [], "delete": []}
    monkeypatch.setattr(vectormem, "index",
                        lambda kind, text, **kw: (
                            calls["index"].append({"kind": kind, **kw}),
                            f"pt-{len(calls['index'])}")[1])
    monkeypatch.setattr(vectormem, "delete_payload",
                        lambda k, v: calls["delete"].append((k, v)) or 0)
    monkeypatch.setattr(vectormem, "search", lambda *a, **k: [])
    app = FastAPI()
    app.include_router(kn.router)
    return TestClient(app), calls


def test_ingest_text(client):
    c, calls = client
    r = c.post("/api/knowledge/ingest",
               json={"text": "Marjio yerel bir asistandır.",
                     "title": "Hakkında"})
    assert r.status_code == 200 and r.json()["ok"]
    assert calls["index"][0]["kind"] == "doc"


def test_ingest_requires_exactly_one_source(client):
    c, _ = client
    assert c.post("/api/knowledge/ingest", json={}).status_code == 400
    assert c.post("/api/knowledge/ingest",
                  json={"path": "a", "url": "b"}).status_code == 400


def test_ingest_file(client, tmp_path):
    c, calls = client
    p = tmp_path / "not.txt"
    p.write_text("dosya içeriği", encoding="utf-8")
    r = c.post("/api/knowledge/ingest", json={"path": str(p)})
    assert r.status_code == 200 and r.json()["ok"]


def test_ingest_file_policy_denied(client, monkeypatch):
    c, _ = client

    class _Deny:
        def check_read(self, path, approved=False):
            class _E:
                data = {"error": "finansal sistem"}
            return _E()

    monkeypatch.setattr(srv, "tools", _Deny())
    r = c.post("/api/knowledge/ingest", json={"path": "C:\\x.txt"})
    assert r.status_code == 403


def test_docs_list_and_delete(client, tmp_path):
    c, _ = client
    p = tmp_path / "n.txt"
    p.write_text("içerik", encoding="utf-8")
    did = c.post("/api/knowledge/ingest",
                 json={"path": str(p)}).json()["doc"]["id"]
    docs = c.get("/api/knowledge/docs").json()["docs"]
    assert len(docs) == 1 and docs[0]["id"] == did
    assert c.delete(f"/api/knowledge/docs/{did}").status_code == 200
    assert c.get("/api/knowledge/docs").json()["docs"] == []
    assert c.delete(f"/api/knowledge/docs/{did}").status_code == 404


def test_search_and_stats(client):
    c, _ = client
    c.post("/api/knowledge/ingest", json={"text": "istatistik testi"})
    s = c.get("/api/knowledge/stats").json()
    assert s["docs"] == 1 and s["chunks"] >= 1
    hits = c.post("/api/knowledge/search", json={"q": "ne var"}).json()
    assert hits["query"] == "ne var" and hits["hits"] == []
