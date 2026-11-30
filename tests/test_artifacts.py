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
