"""Hesap bağlantıları testleri — store, servis kayıt defteri, API."""

from __future__ import annotations

import pytest

from jarviscore.core.connections import ConnectionStore, SERVICES


class TestConnectionStore:
    def test_roundtrip(self, tmp_path):
        cs = ConnectionStore(tmp_path)
        cs.save("github", token="ghp_x", username="kullanici")
        acc = cs.get("github")
        assert acc["token"] == "ghp_x"
        assert acc["username"] == "kullanici"
        assert cs.configured("github")

    def test_public_view_hides_secrets(self, tmp_path):
        cs = ConnectionStore(tmp_path)
        cs.save("gmail", email="a@b.com", app_password="xyz")
        pub = cs.public_view()["gmail"]
        assert pub["email"] == "a@b.com"
        assert "app_password" not in pub

    def test_required_fields_gate(self, tmp_path):
        cs = ConnectionStore(tmp_path)
        cs.save("github", username="sadece-isim")
        assert not cs.configured("github")
        cs.save("github", token="t")
        assert cs.configured("github")

    def test_unknown_service_rejected(self, tmp_path):
        cs = ConnectionStore(tmp_path)
        with pytest.raises(ValueError):
            cs.save("myspace", token="x")

    def test_remove(self, tmp_path):
        cs = ConnectionStore(tmp_path)
        cs.save("openai", api_key="sk-x")
        assert cs.remove("openai")
        assert cs.get("openai") is None
        assert not cs.remove("openai")

    def test_verify_unknown(self, tmp_path):
        cs = ConnectionStore(tmp_path)
        ok, detail = cs.verify("myspace")
        assert not ok and "Bilinmeyen" in detail

    def test_services_registry_shape(self):
        for sid, spec in SERVICES.items():
            assert spec["name"] and spec["fields"]
            assert callable(spec["verify"])
            for f in spec["fields"]:
                assert f["key"] and f["label"]


class TestConnectionsAPI:
    @pytest.fixture
    def client(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient
        from jarviscore.server import app as srv
        from jarviscore.server.app import app
        monkeypatch.setattr(srv, "connections",
                            ConnectionStore(tmp_path))
        monkeypatch.setattr(srv, "journal",
                            type("J", (), {"append": lambda *a, **k: None})())
        return TestClient(app)

    def test_status_lists_services(self, client):
        r = client.get("/api/connections")
        assert r.status_code == 200
        d = r.json()
        ids = {s["id"] for s in d["services"]}
        assert {"github", "gmail", "openai", "anthropic"} <= ids
        assert all(s["configured"] is False for s in d["services"])

    def test_save_and_verify_flow(self, client, monkeypatch):
        r = client.post("/api/connections/github",
                        json={"fields": {"token": "ghp_test",
                                         "username": "x"}})
        assert r.status_code == 200
        assert r.json()["configured"] is True
        # verify → gerçek GitHub çağrısı yapma; stub'la
        from jarviscore.server import app as srv
        monkeypatch.setattr(srv.connections, "verify",
                            lambda s: (True, "@test"))
        r = client.post("/api/connections/github/verify")
        assert r.json() == {"ok": True, "detail": "@test"}

    def test_delete(self, client):
        client.post("/api/connections/openai",
                    json={"fields": {"api_key": "sk-x"}})
        r = client.delete("/api/connections/openai")
        assert r.json()["ok"] is True
        d = client.get("/api/connections").json()
        assert d["accounts"].get("openai") is None
