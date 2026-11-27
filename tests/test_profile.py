"""Ürün profili (core|business|pro) gating regresyon testleri.

Kapsam: core/profile.py katman kararları + /api/profile endpoint +
HTTP middleware'in profiller arası 403 üretmesi.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import marjio.server.app as srv  # noqa: F401 — bootstrap
from marjio.core import profile


@pytest.fixture
def prof():
    """_cached'i test başına sıfırlar."""
    old = profile._cached
    yield profile
    profile._cached = old


class TestProfileTiers:
    def test_default_is_pro(self, prof, monkeypatch):
        monkeypatch.delenv("MARJIO_PROFILE", raising=False)
        monkeypatch.setattr(profile, "PROFILE_FILE",
                            profile.DATA / "__nonexistent__.json")
        prof._cached = None
        assert prof.current() == "pro"

    def test_env_override(self, prof, monkeypatch):
        monkeypatch.setenv("MARJIO_PROFILE", "business")
        prof._cached = None
        assert prof.current() == "business"

    def test_invalid_falls_back(self, prof, monkeypatch):
        monkeypatch.setenv("MARJIO_PROFILE", "enterprise")
        prof._cached = None
        assert prof.current() == "pro"

    def test_api_tiers(self, prof):
        prof._cached = "core"
        assert not prof.api_allowed("/api/social/status")
        assert not prof.api_allowed("/api/media/image")
        assert not prof.api_allowed("/api/quarantine")
        assert prof.api_allowed("/api/chat")
        assert prof.api_allowed("/api/settings")
        assert prof.api_allowed("/api/profile")
        prof._cached = "business"
        assert prof.api_allowed("/api/media/image")
        assert not prof.api_allowed("/api/social/status")
        assert not prof.api_allowed("/api/bots")
        prof._cached = "pro"
        assert prof.api_allowed("/api/social/status")
        assert prof.api_allowed("/api/bots")

    def test_tool_tiers(self, prof):
        prof._cached = "core"
        assert prof.tool_allowed("write_file")
        assert prof.tool_allowed("run_command")
        assert not prof.tool_allowed("web_search")
        assert not prof.tool_allowed("image")
        assert not prof.tool_allowed("social_post")
        prof._cached = "business"
        assert prof.tool_allowed("web_search")
        assert prof.tool_allowed("tts")
        assert prof.tool_allowed("custom:mytool")
        assert not prof.tool_allowed("forge_tool")
        prof._cached = "pro"
        assert prof.tool_allowed("forge_tool")
        assert prof.tool_allowed("social_post")

    def test_section_tiers(self, prof):
        prof._cached = "core"
        assert not prof.section_allowed("medya")
        assert not prof.section_allowed("sosyal")
        assert prof.section_allowed("chat")
        prof._cached = "business"
        assert prof.section_allowed("medya")
        assert not prof.section_allowed("sosyal")
        prof._cached = "pro"
        assert prof.section_allowed("sosyal")

    def test_set_profile_roundtrip(self, prof, tmp_path, monkeypatch):
        f = tmp_path / "profile.json"
        monkeypatch.setattr(profile, "PROFILE_FILE", f)
        prof._cached = None
        r = prof.set_profile("business")
        assert r["ok"] and prof.current() == "business"
        assert f.exists()
        r = prof.set_profile("gold")
        assert not r["ok"]


class TestProfileApi:
    @pytest.fixture
    def client(self):
        return TestClient(srv.app)

    def test_profile_endpoint(self, client, prof):
        prof._cached = "pro"
        r = client.get("/api/profile")
        assert r.status_code == 200
        assert r.json()["profile"] == "pro"

    def test_middleware_blocks_gated_api(self, client, prof):
        prof._cached = "core"
        r = client.get("/api/social/status")
        assert r.status_code == 403
        assert "core" in r.json()["detail"]
        # core yollar açık kalır
        r2 = client.get("/api/version")
        assert r2.status_code == 200
        prof._cached = "pro"
        # pro'da aynı istek profile takılmaz (içerik farklı olabilir)
        r3 = client.get("/api/social/status")
        assert r3.status_code != 403 or "profil" not in \
            str(r3.json().get("detail", ""))
