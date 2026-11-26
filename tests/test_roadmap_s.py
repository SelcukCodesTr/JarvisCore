"""Faz S (2026-11-26) denetim bulguları için regresyon testleri.

Kapsam: S4 (seen_release GET), S7 (MCP kurulum tespiti), S11 (sosyal
paylaşım limiti), S12 (YouTube 308), S39 (bozuk settings), S40
(linkcheck DNS/SSRF), S41 (toplu onay), S32 (silme komutu koruması).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# Diğer test dosyaları gibi önce bootstrap'ı yükle — aksi halde
# routes/* doğrudan import edildiğinde app kısmi başlatılır.
import jarviscore.server.app  # noqa: E402,F401


class TestS39CorruptSettings:
    def test_corrupt_file_quarantined_and_no_overwrite(self, tmp_path):
        from jarviscore.core.settings import SettingsStore

        path = tmp_path / "settings.json"
        path.write_text("{bozuk json", encoding="utf-8")
        store = SettingsStore(path)

        assert store.corrupt is True
        assert (tmp_path / "settings.corrupt").exists()
        assert list((tmp_path / "backups").glob("corrupt-settings-*.json"))
        res = store.update("media", {"video_steps": 20})
        assert res["ok"] is False
        assert path.read_text(encoding="utf-8") == "{bozuk json"

    def test_healthy_file_not_quarantined(self, tmp_path):
        from jarviscore.core.settings import SettingsStore

        path = tmp_path / "settings.json"
        path.write_text(json.dumps({"media": {"video_steps": 12}}),
                        encoding="utf-8")
        store = SettingsStore(path)
        assert store.corrupt is False
        assert not (tmp_path / "settings.corrupt").exists()


class TestS4SeenRelease:
    @pytest.fixture
    def client(self, tmp_path, monkeypatch):
        from jarviscore.server.routes import releases

        data = tmp_path / "data"
        data.mkdir()
        monkeypatch.setattr(releases, "DATA", data)
        try:
            import jarviscore.server.app as srv
            monkeypatch.setattr(srv, "DATA", data)
        except Exception:
            pass
        app = FastAPI()
        app.include_router(releases.router)
        return TestClient(app)

    def test_get_reflects_post(self, client):
        assert client.get("/api/releases/seen").json()["seen"] is False
        r = client.post("/api/releases/seen", json={"version": "2.2.24"})
        assert r.status_code == 200
        data = client.get("/api/releases/seen").json()
        assert data == {"seen": True, "version": "2.2.24"}


class TestS7McpInstalledDetection:
    def test_git_mcp_detected_from_short_name(self, monkeypatch):
        import jarviscore.core.mcp as m

        monkeypatch.setattr(m.mcp, "list_servers",
                            lambda: [{"name": "git"}])
        item = next(x for x in m.catalog() if x["id"] == "git-mcp")
        assert item["installed"] is True

    def test_uninstalled_stays_false(self, monkeypatch):
        import jarviscore.core.mcp as m

        monkeypatch.setattr(m.mcp, "list_servers",
                            lambda: [{"name": "sqlite"}])
        item = next(x for x in m.catalog() if x["id"] == "git-mcp")
        assert item["installed"] is False


class TestS11SocialLimits:
    class _Settings:
        def __init__(self, hour=0, day=0):
            self.hour, self.day = hour, day

        def get(self, group, key, default=None):
            return {"social_max_posts_hour": self.hour,
                    "social_max_posts_day": self.day}.get(key, default)

    class _Social:
        def __init__(self):
            self.calls = []

        def post(self, platform, content, *, approved=False):
            self.calls.append(platform)
            from jarviscore.core.social.base import PostResult
            return PostResult(True, platform, post_id="x")

    def _pipe(self, settings):
        import jarviscore.server.app as srv
        from jarviscore.core.social.pipeline import ContentPipeline
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(srv, "settings", settings)
        return ContentPipeline(self._Social()), monkeypatch

    def test_daily_limit_blocks(self):
        settings = self._Settings(day=1)
        pipe, mp = self._pipe(settings)
        try:
            r1 = pipe.publish({"instagram": {}}, approved=True)
            r2 = pipe.publish({"instagram": {}}, approved=True)
            assert r1["instagram"].ok is True
            assert r2["instagram"].ok is False
            assert "günlük" in r2["instagram"].error.lower()
            assert len(pipe.social.calls) == 1
        finally:
            mp.undo()

    def test_limits_zero_keeps_behavior(self):
        pipe, mp = self._pipe(self._Settings())
        try:
            for _ in range(3):
                assert pipe.publish({"instagram": {}},
                                    approved=True)["instagram"].ok
            assert len(pipe.social.calls) == 3
        finally:
            mp.undo()


class TestS12YoutubeResume:
    def test_308_resumes_from_range(self, tmp_path, monkeypatch):
        import urllib.error
        import urllib.request
        from email.message import Message

        from jarviscore.core.social.youtube import YouTubeAdapter

        src = tmp_path / "v.mp4"
        chunk = 8 * 1024 * 1024
        src.write_bytes(b"x" * (chunk + 4))

        calls = []

        class Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"id":"abc"}'

        def fake_urlopen(req, timeout=None):
            hdrs = {k.lower(): v for k, v in req.header_items()}
            calls.append(hdrs.get("content-range"))
            if len(calls) == 1:
                hdrs = Message()
                hdrs["Range"] = f"bytes=0-{chunk - 1}"
                raise urllib.error.HTTPError(
                    req.full_url, 308, "Resume Incomplete", hdrs, None)
            return Resp()

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
        adapter = YouTubeAdapter(object())
        code, raw = adapter._resumable_put("https://upload", "t",
                                           str(src), chunk + 4)
        assert code == 200 and b'"id"' in raw
        assert calls == [f"bytes 0-{chunk - 1}/{chunk + 4}",
                         f"bytes {chunk}-{chunk + 3}/{chunk + 4}"]


class TestS40LinkcheckDns:
    def test_domain_resolving_to_private_ip_blocked(self, monkeypatch):
        import jarviscore.server.app  # noqa: F401 — import sırasını düzelt
        from jarviscore.server.routes.chat import _impl

        def fake_getaddrinfo(host, port):
            return [(2, 1, 6, "", ("127.0.0.1", 0))]

        monkeypatch.setattr("socket.getaddrinfo", fake_getaddrinfo)
        assert _impl._linkcheck_blocked_host("https://ornek.invalid/x") is True

    def test_public_domain_allowed(self):
        import jarviscore.server.app  # noqa: F401
        from jarviscore.server.routes.chat import _impl

        assert _impl._linkcheck_blocked_host("https://example.com/x") is False


class TestS41BulkApproveResilience:
    def test_unknown_tool_skipped(self):
        from jarviscore.server.pending import _exec_pending_kw

        out = _exec_pending_kw({"kind": "tool", "tool": "yok-araç",
                                "path": "x"})
        assert "atlandı" in out


class TestS32DeleteCommandGuard:
    def test_delete_patterns_detected(self):
        from jarviscore.core.tools import ToolLayer

        tl = object.__new__(ToolLayer)
        assert tl._is_delete_command("del C:\\x.txt") is True
        assert tl._is_delete_command("cmd /c del C:\\x.txt") is True
        assert tl._is_delete_command("echo hi & rm -rf /tmp/x") is True
        assert tl._is_delete_command("echo hi") is False
