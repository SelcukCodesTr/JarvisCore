"""Baileys WhatsApp köprüsü (core/wa_bridge.py) + gateway yönlendirme
testleri. Node süreci başlatılmaz — her şey mock'lanır."""
from __future__ import annotations

import json

import pytest

from marjio.core import wa_bridge, whatsapp as wa


@pytest.fixture
def bridge_tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(wa_bridge, "DATA", tmp_path)
    monkeypatch.setattr(wa_bridge, "STATE_FILE", tmp_path / "s.json")
    monkeypatch.setattr(wa_bridge, "BRIDGE_DIR", tmp_path)
    monkeypatch.setattr(wa_bridge, "_proc", None)
    monkeypatch.setattr(wa_bridge, "_state",
                        {"running": False, "connected": False,
                         "phone": "", "qr": "", "qr_ts": 0.0,
                         "last_error": "", "started_at": 0.0})
    return tmp_path


class TestBridgeState:
    def test_status_defaults(self, bridge_tmp, monkeypatch):
        monkeypatch.setattr(wa_bridge.shutil, "which",
                            lambda x: "/usr/bin/node")
        st = wa_bridge.status()
        assert st["running"] is False and st["node_ok"]
        assert st["bridge_installed"] is False

    def test_qr_stale_after_30s(self, bridge_tmp, monkeypatch):
        import time
        monkeypatch.setattr(wa_bridge, "_state",
                            {**wa_bridge._state, "qr": "ABC",
                             "qr_ts": time.time() - 60})
        st = wa_bridge.status()
        assert st["qr"] == "" and st["qr_stale"]

    def test_start_without_node_modules(self, bridge_tmp):
        res = wa_bridge.start()
        assert not res["ok"] and "npm install" in res["error"]

    def test_send_when_not_running(self, bridge_tmp):
        res = wa_bridge.send("905551112233", "merhaba")
        assert not res["ok"] and "çalışmıyor" in res["error"]


class TestGatewayRouting:
    @pytest.fixture
    def cfg(self, monkeypatch):
        vals = {"enabled": True, "gateway": "baileys",
                "phone_number_id": "", "access_token": "",
                "verify_token": "", "app_secret": "",
                "api_version": "v21.0", "auto_reply": True}
        monkeypatch.setattr(wa, "_cfg", lambda k, d=None: vals.get(k, d))
        return vals

    def test_configured_baileys_needs_no_meta_fields(self, cfg):
        assert wa.configured()

    def test_send_routes_to_bridge(self, cfg, monkeypatch):
        sent = []
        monkeypatch.setattr(wa_bridge, "send",
                            lambda to, text: sent.append((to, text))
                            or {"ok": True})
        r = wa.send_text("905551112233", "selam")
        assert r["ok"] and sent == [("905551112233", "selam")]

    def test_status_includes_bridge(self, cfg, monkeypatch):
        monkeypatch.setattr(wa_bridge, "status",
                            lambda: {"running": True, "connected": True,
                                     "phone": "9055", "qr": "",
                                     "node_ok": True,
                                     "bridge_installed": True,
                                     "last_error": ""})
        st = wa.status()
        assert st["gateway"] == "baileys"
        assert st["bridge"]["connected"] is True

    def test_handle_text_message_dedupe(self, cfg, monkeypatch,
                                        tmp_path):
        monkeypatch.setattr(wa, "SEEN_FILE", tmp_path / "seen.json")
        monkeypatch.setattr(wa, "DATA", tmp_path)
        started = []
        monkeypatch.setattr("marjio.core.jobs.start",
                            lambda *a, **kw: started.append(a))
        r1 = wa.handle_text_message("9055", "merhaba", mid="m1")
        r2 = wa.handle_text_message("9055", "merhaba", mid="m1")
        assert r1["accepted"] == 1 and r2.get("duplicate")
        assert len(started) == 1

    def test_handle_text_message_nontext(self, cfg, monkeypatch):
        sent = []
        monkeypatch.setattr(wa_bridge, "send",
                            lambda to, t: sent.append((to, t))
                            or {"ok": True})
        r = wa.handle_text_message("9055", "  ")
        assert r.get("nontext") and sent

    def test_handle_text_message_auto_reply_off(self, cfg, monkeypatch):
        cfg["auto_reply"] = False
        logged = []

        class _J:
            def append(self, *a, **kw):
                logged.append(a)

        import marjio.server.app as _app
        monkeypatch.setattr(_app, "journal", _J(), raising=False)
        r = wa.handle_text_message("9055", "merhaba")
        assert r["accepted"] == 0 and logged
