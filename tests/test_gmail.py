"""Gmail istemcisi testleri — ağ çağrıları mock'lanır."""
from __future__ import annotations

import base64
import json

import pytest

from marjio.core import gmail


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _msg_payload(text: str, mime: str = "text/plain") -> dict:
    return {"mimeType": mime,
            "body": {"data": _b64(text)},
            "headers": [
                {"name": "From", "value": "a@b.com"},
                {"name": "Subject", "value": "Test"},
                {"name": "Date", "value": "Mon, 1 Jan 2026"},
            ]}


class TestDecodeBody:
    def test_plain_text(self):
        p = _msg_payload("Merhaba dünya")
        assert gmail._decode_body(p) == "Merhaba dünya"

    def test_multipart_prefers_plain(self):
        payload = {
            "mimeType": "multipart/alternative",
            "parts": [
                {"mimeType": "text/plain",
                 "body": {"data": _b64("düz metin")}},
                {"mimeType": "text/html",
                 "body": {"data": _b64("<p>html</p>")}},
            ],
        }
        assert gmail._decode_body(payload) == "düz metin"

    def test_html_fallback_strips_tags(self):
        payload = {
            "mimeType": "multipart/alternative",
            "parts": [
                {"mimeType": "text/html",
                 "body": {"data": _b64("<p>Merhaba <b>dünya</b></p>")}},
            ],
        }
        out = gmail._decode_body(payload)
        assert "Merhaba" in out and "dünya" in out and "<" not in out


class TestListMessages:
    def test_empty_query_uses_inbox(self, monkeypatch):
        calls = []

        def fake_api(method, path, body=None, **kw):
            calls.append((method, path))
            if "metadataHeaders" in path:
                return {"threadId": "t1", "snippet": "özet",
                        "payload": {"headers": [
                            {"name": "From", "value": "x@y.com"},
                            {"name": "Subject", "value": "Konu"},
                            {"name": "Date", "value": "bugün"}]}}
            return {"messages": [{"id": "m1"}]}

        monkeypatch.setattr(gmail, "_api", fake_api)
        monkeypatch.setattr(gmail, "access_token", lambda: "tok")
        res = gmail.list_messages()
        assert res["count"] == 1
        assert res["messages"][0]["subject"] == "Konu"
        assert "labelIds=INBOX" in calls[0][1]

    def test_query_passthrough(self, monkeypatch):
        seen = {}

        def fake_api(method, path, body=None, **kw):
            seen["path"] = path
            if "metadataHeaders" in path:
                return {"payload": {"headers": []}}
            return {"messages": []}

        monkeypatch.setattr(gmail, "_api", fake_api)
        monkeypatch.setattr(gmail, "access_token", lambda: "tok")
        gmail.list_messages(query="is:unread from:a@b.com",
                            label_ids="")
        assert "is%3Aunread" in seen["path"] or "is:unread" in seen["path"]


class TestReadSend:
    def test_read_message(self, monkeypatch):
        monkeypatch.setattr(gmail, "access_token", lambda: "tok")

        def fake_api(method, path, body=None, **kw):
            assert "format=full" in path
            return {"threadId": "t1", "payload": _msg_payload("içerik")}

        monkeypatch.setattr(gmail, "_api", fake_api)
        res = gmail.read_message("m1")
        assert res["body"] == "içerik"
        assert res["subject"] == "Test"

    def test_read_requires_id(self):
        with pytest.raises(gmail.GmailError):
            gmail.read_message("")

    def test_send_builds_raw_mime(self, monkeypatch):
        monkeypatch.setattr(gmail, "access_token", lambda: "tok")
        sent = {}

        def fake_api(method, path, body=None, **kw):
            assert method == "POST" and path == "/messages/send"
            sent["raw"] = body["raw"]
            return {"id": "sent1", "threadId": "th1"}

        monkeypatch.setattr(gmail, "_api", fake_api)
        res = gmail.send_message("kisi@example.com", "Konu",
                                 "Test başarılı.")
        assert res["sent"] is True and res["id"] == "sent1"
        mime = base64.urlsafe_b64decode(
            sent["raw"] + "=" * (-len(sent["raw"]) % 4)).decode()
        assert "To: kisi@example.com" in mime
        assert "Subject: Konu" in mime
        payload_b64 = mime.split("\n\n", 1)[1].strip()
        assert base64.b64decode(payload_b64).decode() == "Test başarılı."

    def test_send_validates(self):
        with pytest.raises(gmail.GmailError):
            gmail.send_message("", "K", "i")
        with pytest.raises(gmail.GmailError):
            gmail.send_message("adres-degil", "K", "i")


class TestAccessToken:
    def test_not_connected(self, monkeypatch):
        monkeypatch.setattr(gmail, "_google_record", lambda: None)
        with pytest.raises(gmail.GmailError, match="bağlı değil"):
            gmail.access_token()

    def test_fresh_token_no_refresh(self, monkeypatch):
        import time
        monkeypatch.setattr(gmail, "_google_record", lambda: {
            "account_id": "u1", "access_token": "fresh",
            "expires_at": time.time() + 3600})
        assert gmail.access_token() == "fresh"

    def test_refresh_flow(self, monkeypatch):
        import time
        saved = {}
        monkeypatch.setattr(gmail, "_google_record", lambda: {
            "account_id": "u1", "access_token": "old",
            "refresh_token": "rt",
            "expires_at": time.time() - 10})
        monkeypatch.setattr(gmail, "_oauth", type("O", (), {
            "app_creds": staticmethod(
                lambda p: {"client_id": "cid", "client_secret": "sec"})}))
        monkeypatch.setattr(gmail, "_save_token",
                            lambda acc, tok, exp: saved.update(
                                tok=tok))

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"access_token": "new",
                                   "expires_in": 3600}).encode()

        monkeypatch.setattr(gmail.urllib.request, "urlopen",
                            lambda req, timeout=0: _Resp())
        assert gmail.access_token() == "new"
        assert saved["tok"] == "new"
