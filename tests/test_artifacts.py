"""Artifact deposu + araç katmanı testleri."""
from __future__ import annotations

import pytest

from marjio.core import artifacts
from marjio.core.journal import Journal
from marjio.core.tools import ToolLayer
from marjio.policy.engine import PolicyEngine
from marjio.policy.model import PermissionMode


@pytest.fixture
def store(tmp_path, monkeypatch):
    root = tmp_path / "artifacts"
    root.mkdir()
    monkeypatch.setattr(artifacts, "ROOT", root)
    return root


@pytest.fixture
def tools(tmp_path):
    engine = PolicyEngine(PermissionMode.SERBEST)
    journal = Journal(tmp_path / "journal.jsonl")
    return ToolLayer(engine, journal)


class TestArtifactStore:
    def test_create_get_roundtrip(self, store):
        res = artifacts.create("Rapor", "markdown", "# Başlık\nmetin",
                               conversation_id="c1")
        assert res["ok"]
        aid = res["id"]
        a = artifacts.get(aid)
        assert a["title"] == "Rapor" and a["kind"] == "markdown"
        assert "# Başlık" in a["content"]
        assert a["current"] == 1

    def test_update_creates_version(self, store):
        res = artifacts.create("Not", "text", "v1 içerik")
        aid = res["id"]
        artifacts.update(aid, content="v2 içerik", note="revize")
        a = artifacts.get(aid)
        assert a["content"] == "v2 içerik"
        assert a["current"] == 2
        assert artifacts.version_content(aid, 1) == "v1 içerik"
        vs = artifacts.versions(aid)
        assert [v["v"] for v in vs] == [1, 2]

    def test_update_title_only_no_version(self, store):
        res = artifacts.create("Eski", "text", "içerik")
        aid = res["id"]
        artifacts.update(aid, title="Yeni")
        a = artifacts.get(aid)
        assert a["title"] == "Yeni" and a["current"] == 1

    def test_listing_and_delete(self, store):
        r1 = artifacts.create("A", "text", "x", conversation_id="c1")
        r2 = artifacts.create("B", "text", "y", conversation_id="c2")
        all_l = artifacts.listing()
        assert len(all_l) == 2
        c1 = artifacts.listing(conversation_id="c1")
        assert len(c1) == 1 and c1[0]["id"] == r1["id"]
        assert artifacts.delete(r1["id"]) is True
        assert artifacts.get(r1["id"]) is None
        assert artifacts.delete("../../../etc") is False

    def test_kind_fallback_and_content_cap(self, store):
        res = artifacts.create("T", "olmayan-tur", "x" * (401 * 1024))
        a = artifacts.get(res["id"])
        assert a["kind"] == "text"
        assert len(a["content"]) <= artifacts.MAX_CONTENT


class TestArtifactTools:
    def test_create_via_toollayer(self, tools, store):
        r = tools.artifact_create(title="Test Eseri",
                                  kind="markdown", content="# Selam")
        assert r.ok, r.data
        aid = r.data["id"]
        assert artifacts.get(aid)["title"] == "Test Eseri"

    def test_update_via_toollayer(self, tools, store):
        r = tools.artifact_create(title="N", content="eski")
        aid = r.data["id"]
        r2 = tools.artifact_update(artifact_id=aid, content="yeni")
        assert r2.ok
        assert artifacts.get(aid)["content"] == "yeni"

    def test_list_and_get(self, tools, store):
        tools.artifact_create(title="Liste", content="icerik")
        rl = tools.artifact_list()
        assert rl.ok and rl.data["count"] == 1
        aid = rl.data["artifacts"][0]["id"]
        rg = tools.artifact_get(artifact_id=aid)
        assert rg.ok and "icerik" in rg.data["artifact"]["content"]

    def test_get_missing(self, tools, store):
        r = tools.artifact_get(artifact_id="yok-boyle")
        assert not r.ok


class TestArtifactExport:
    def test_raw_formats(self, store):
        from marjio.core import artifact_export
        r = artifacts.create("R", "markdown", "# Başlık\n- madde")
        aid = r["id"]
        data, fn, mime = artifact_export.export(aid, "md")
        assert fn == "R.md" and "Başlık".encode() in data
        data, fn, mime = artifact_export.export(aid, "html")
        assert mime.startswith("text/html")

    def test_office_formats(self, store):
        pytest.importorskip("docx")
        pytest.importorskip("pptx")
        pytest.importorskip("reportlab")
        from marjio.core import artifact_export
        r = artifacts.create("Sunum", "slides",
                             '[{"title":"G","bullets":["a"]}]')
        aid = r["id"]
        for fmt, magic in (("docx", b"PK"), ("pdf", b"%PDF"),
                           ("pptx", b"PK")):
            data, fn, mime = artifact_export.export(aid, fmt)
            assert data[:2] == magic[:2] or data[:4] == magic[:4]
            assert fn.endswith("." + fmt)

    def test_parse_slides_markdown_fallback(self, store):
        from marjio.core import artifact_export
        md = "# Kapak\nalt bilgi\n---\n# Plan\n- a\n- b"
        slides = artifact_export.parse_slides(md, "markdown")
        assert len(slides) == 2
        assert slides[0]["title"] == "Kapak"
        assert "a" in slides[1]["bullets"]

    def test_export_missing_and_bad_format(self, store):
        from marjio.core import artifact_export
        with pytest.raises(KeyError):
            artifact_export.export("yok", "md")
        r = artifacts.create("T", "text", "x")
        with pytest.raises(ValueError):
            artifact_export.export(r["id"], "exe")


class TestSharePage:
    """GET /eser/{id} — paylaşılabilir bağımsız eser sayfası."""

    def _client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from marjio.server.routes import artifacts as art_routes
        app = FastAPI()
        app.include_router(art_routes.router)
        return TestClient(app)

    def test_markdown_share_page(self, store):
        res = artifacts.create("Paylasilan", "markdown",
                               "# Baslik\nIcerik satiri")
        r = self._client().get(f"/eser/{res['id']}")
        assert r.status_code == 200
        assert "text/html" in r.headers["content-type"]
        assert "Paylasilan" in r.text and "Icerik satiri" in r.text

    def test_code_share_page_escaped(self, store):
        res = artifacts.create("Kod", "code", "if a < b: pass")
        r = self._client().get(f"/eser/{res['id']}")
        assert r.status_code == 200
        assert "&lt;" in r.text          # HTML escape uygulandı
        assert "Kod" in r.text

    def test_share_page_missing_404(self, store):
        r = self._client().get("/eser/yok-boyle")
        assert r.status_code == 404
