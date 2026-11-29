"""WhatsApp köprüsü (core/whatsapp.py + routes/whatsapp) regresyon testleri.

Kapsam: webhook doğrulama, imza kontrolü, mesaj dedupe'i, enabled
kapısı ve /api/whatsapp/* endpoint'leri. Ağ çağrıları monkeypatch'li.
"""
from __future__ import annotations

import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

import marjio.server.app as srv  # noqa: F401 — bootstrap
from marjio.core import whatsapp as wa


@pytest.fixture
def wa_cfg(monkeypatch, tmp_path):
    """Ayarları ve dosya yollarını teste izole eder."""
    monkeypatch.setattr(wa, "SEEN_FILE", tmp_path / "seen.json")
    monkeypatch.setattr(wa, "CHATS_FILE", tmp_path / "chats.json")
    monkeypatch.setattr(wa, "DATA", tmp_path)
    vals = {
        "enabled": True, "phone_number_id": "12345",
        "access_token": "GIZLI_TOKEN_ABC", "verify_token": "vtok",
        "app_secret": "GIZLI_SECRET_XYZ", "api_version": "v21.0",
        "auto_reply": True,
    }
    monkeypatch.setattr(wa, "_cfg", lambda k, d=None: vals.get(k, d))
    return vals


def _payload(text="merhaba", mid="wamid.1", sender="905551112233"):
    return {"entry": [{"changes": [{"value": {
        "metadata": {"phone_number_id": "12345"},
        "messages": [{"id": mid, "from": sender, "type": "text",
                      "text": {"body": text}}]}}]}]}


class TestVerify:
    def test_challenge_ok(self, wa_cfg):
        assert wa.verify_challenge("subscribe", "vtok", "abc") == "abc"
        assert wa.verify_challenge("subscribe", "yanlis", "abc") is None
        assert wa.verify_challenge("unsubscribe", "vtok", "abc") is None

    def test_signature(self, wa_cfg):
        raw = b'{"a":1}'
        sig = "sha256=" + hmac.new(b"GIZLI_SECRET_XYZ", raw,
                                   hashlib.sha256).hexdigest()
        assert wa.verify_signature(raw, sig)
        assert not wa.verify_signature(raw, "sha256=bozuk")
        assert not wa.verify_signature(raw, "")

    def test_signature_skipped_without_secret(self, wa_cfg):
        wa_cfg["app_secret"] = ""
        assert wa.verify_signature(b"x", "")


class TestIncoming:
    def test_disabled_is_noop(self, monkeypatch, tmp_path):
        monkeypatch.setattr(wa, "_cfg",
                            lambda k, d=None: False if k == "enabled"
                            else d)
        r = wa.handle_incoming(_payload())
        assert r["ok"] and r.get("note") == "whatsapp kapalı"

    def test_text_message_accepted(self, wa_cfg, monkeypatch):
        started = []
        monkeypatch.setattr(
            "marjio.core.jobs.start",
            lambda *a, **kw: started.append(a))
        r = wa.handle_incoming(_payload())
        assert r["accepted"] == 1 and len(started) == 1

    def test_duplicate_mid_dropped(self, wa_cfg, monkeypatch):
        monkeypatch.setattr("marjio.core.jobs.start",
                            lambda *a, **kw: None)
        assert wa.handle_incoming(_payload())["accepted"] == 1
        assert wa.handle_incoming(_payload())["accepted"] == 0

    def test_other_phone_number_ignored(self, wa_cfg, monkeypatch):
        p = _payload()
        p["entry"][0]["changes"][0]["value"]["metadata"][
            "phone_number_id"] = "99999"
        assert wa.handle_incoming(p)["accepted"] == 0

    def test_statuses_ignored(self, wa_cfg):
        p = {"entry": [{"changes": [{"value": {
            "metadata": {"phone_number_id": "12345"},
            "statuses": [{"id": "x"}]}}]}]}
        assert wa.handle_incoming(p)["accepted"] == 0

    def test_auto_reply_off_logs_only(self, wa_cfg, monkeypatch):
        wa_cfg["auto_reply"] = False
        logged = []

        class _J:
            def append(self, *a, **kw):
                logged.append(a)

        import marjio.server.app as _app
        monkeypatch.setattr(_app, "journal", _J(), raising=False)
        r = wa.handle_incoming(_payload())
        assert r["accepted"] == 0 and logged


class TestSenderGate:
    """allowed_numbers beyaz listesi + rate_limit_per_hour."""

    def _reset_rate(self):
        wa._rate_hits.clear()
        wa._rate_notice.clear()
        wa._gate_logged.clear()

    def test_allowed_list_blocks_stranger(self, wa_cfg, monkeypatch):
        self._reset_rate()
        wa_cfg["allowed_numbers"] = ["905550000000"]
        started = []
        monkeypatch.setattr("marjio.core.jobs.start",
                            lambda *a, **kw: started.append(a))
        r = wa.handle_text_message("905551112233", "merhaba",
                                   mid="w1")
        assert r.get("blocked") == "allowed_numbers"
        assert not started
        # listedeki numara geçer
        r2 = wa.handle_text_message("905550000000", "merhaba",
                                    mid="w2")
        assert r2.get("accepted") == 1 and len(started) == 1

    def test_rate_limit_throttles(self, wa_cfg, monkeypatch):
        self._reset_rate()
        wa_cfg["rate_limit_per_hour"] = 2
        started = []
        monkeypatch.setattr("marjio.core.jobs.start",
                            lambda *a, **kw: started.append(a))
        assert wa.handle_text_message("1", "a", mid="r1")["accepted"] == 1
        assert wa.handle_text_message("1", "b", mid="r2")["accepted"] == 1
        r3 = wa.handle_text_message("1", "c", mid="r3")
        assert r3.get("throttled") and len(started) == 2
        # başka numara etkilenmez
        assert wa.handle_text_message("2", "x", mid="r4")[
            "accepted"] == 1

    def test_rate_limit_zero_unlimited(self, wa_cfg, monkeypatch):
        self._reset_rate()
        wa_cfg["rate_limit_per_hour"] = 0
        monkeypatch.setattr("marjio.core.jobs.start",
                            lambda *a, **kw: None)
        for i in range(5):
            assert wa.handle_text_message("9", "m", mid=f"u{i}")[
                "accepted"] == 1


class TestStatus:
    def test_no_secrets_leak(self, wa_cfg):
        s = wa.status()
        assert s["configured"] and s["has_token"]
        out = json.dumps(s)
        assert "GIZLI_TOKEN_ABC" not in out
        assert "GIZLI_SECRET_XYZ" not in out
        assert "vtok" not in out


class TestEndpoints:
    @pytest.fixture
    def client(self, wa_cfg):
        return TestClient(srv.app)

    def test_verify_endpoint(self, client):
        r = client.get("/api/whatsapp/webhook",
                       params={"hub.mode": "subscribe",
                               "hub.verify_token": "vtok",
                               "hub.challenge": "ch123"})
        assert r.status_code == 200 and r.text == "ch123"
        r2 = client.get("/api/whatsapp/webhook",
                        params={"hub.mode": "subscribe",
                                "hub.verify_token": "y",
                                "hub.challenge": "ch123"})
        assert r2.status_code == 403

    def test_post_bad_signature(self, client, monkeypatch):
        wa._cfg("app_secret")  # noqa: B018 — fixture zaten kurulu
        r = client.post("/api/whatsapp/webhook",
                        content=b"{}",
                        headers={"x-hub-signature-256": "sha256=x"})
        assert r.status_code == 403

    def test_post_ok(self, client, monkeypatch):
        monkeypatch.setattr("marjio.core.jobs.start",
                            lambda *a, **kw: None)
        raw = json.dumps(_payload()).encode()
        sig = "sha256=" + hmac.new(b"GIZLI_SECRET_XYZ", raw,
                                   hashlib.sha256).hexdigest()
        r = client.post("/api/whatsapp/webhook", content=raw,
                        headers={"content-type": "application/json",
                                 "x-hub-signature-256": sig})
        assert r.status_code == 200 and r.json()["accepted"] == 1

    def test_status_endpoint(self, client):
        r = client.get("/api/whatsapp/status")
        assert r.status_code == 200
        assert "access_token" not in r.text

    def test_test_endpoint_no_config(self, client, monkeypatch):
        monkeypatch.setattr(wa, "_cfg",
                            lambda k, d=None: "" if k ==
                            "phone_number_id" else d)
        r = client.post("/api/whatsapp/test",
                        json={"to": "905551112233"})
        assert r.status_code == 400
