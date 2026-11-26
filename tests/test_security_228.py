"""v2.2.8 güvenlik sertleştirme testleri — rate limit, token scope,
MCP argüman hijyeni."""

import time

import pytest

from jarviscore.core.ratelimit import RateLimiter
from jarviscore.core.mcp import MCPManager


class TestRateLimiter:
    def test_allows_under_limit(self):
        rl = RateLimiter()
        for _ in range(5):
            ok, _ = rl.allow("k", 5, 60)
            assert ok

    def test_blocks_over_limit(self):
        rl = RateLimiter()
        for _ in range(3):
            rl.allow("k", 3, 60)
        ok, retry = rl.allow("k", 3, 60)
        assert not ok
        assert 0 < retry <= 60

    def test_window_expires(self):
        rl = RateLimiter()
        rl.allow("k", 1, 0.05)
        assert not rl.allow("k", 1, 0.05)[0]
        time.sleep(0.15)   # S8 — kayan pencere sınırında flakiness
        assert rl.allow("k", 1, 0.05)[0]

    def test_keys_isolated(self):
        rl = RateLimiter()
        for _ in range(2):
            rl.allow("a", 2, 60)
        assert not rl.allow("a", 2, 60)[0]
        assert rl.allow("b", 2, 60)[0]

    def test_reset(self):
        rl = RateLimiter()
        rl.allow("k", 1, 60)
        rl.reset()
        assert rl.allow("k", 1, 60)[0]


class TestTokenScopes:
    """_scope_allows mantığı — middleware'siz birim testi."""

    def _allows(self, scope, method, path):
        from jarviscore.server import app as srv
        return srv._scope_allows(scope, method, path)

    def test_admin_everything(self):
        assert self._allows("admin", "DELETE", "/api/settings/system")
        assert self._allows("admin", "POST", "/api/backup")
        assert self._allows("admin", "GET", "/api/backups/x/download")

    def test_read_get_only(self):
        assert self._allows("read", "GET", "/api/conversations")
        assert self._allows("read", "GET", "/api/status")
        assert not self._allows("read", "POST", "/api/chat")
        assert not self._allows("read", "PUT", "/api/settings/system")

    def test_read_blocked_sensitive_get(self):
        assert not self._allows("read", "GET",
                                "/api/backups/yedek.zip/download")
        assert not self._allows("read", "GET", "/api/conversations-export")

    def test_write_normal_ok_admin_blocked(self):
        assert self._allows("write", "POST", "/api/chat")
        assert self._allows("write", "POST", "/api/tools/call")
        assert self._allows("write", "GET", "/api/conversations")
        assert not self._allows("write", "PUT", "/api/settings/system")
        assert not self._allows("write", "POST", "/api/backup")
        assert not self._allows("write", "POST", "/api/mcp/servers")
        assert not self._allows("write", "POST", "/api/custom-tools")
        assert not self._allows("write", "POST", "/api/quarantine/purge")
        assert not self._allows("write", "POST", "/api/capability/install")


class TestMcpArgHygiene:
    @pytest.fixture()
    def mgr(self, tmp_path):
        return MCPManager(tmp_path / "m.json")

    def test_normal_args_ok(self, mgr):
        rec = mgr.add_server(name="s", command="npx",
                             args=["-y", "@scope/pkg", "--flag", "val"])
        assert rec["args"] == ["-y", "@scope/pkg", "--flag", "val"]

    @pytest.mark.parametrize("flag", ["-c", "--eval", "-e",
                                      "--command", "--call"])
    def test_inline_exec_rejected(self, mgr, flag):
        with pytest.raises(ValueError, match="inline"):
            mgr.add_server(name="s", command="python", args=[flag, "x"])
        with pytest.raises(ValueError, match="inline"):
            mgr.add_server(name="s", command="npx", args=[flag, "x"])

    def test_non_interpreter_flag_ok(self, mgr):
        # git gibi interpreter olmayan komutlarda -c yasak değil
        rec = mgr.add_server(name="s", command="git", args=["-c", "a=b"])
        assert rec["args"] == ["-c", "a=b"]

    def test_control_chars_rejected(self, mgr):
        with pytest.raises(ValueError, match="Geçersiz"):
            mgr.add_server(name="s", command="npx", args=["ok\x00bad"])
        with pytest.raises(ValueError, match="Geçersiz"):
            mgr.add_server(name="s", command="npx", args=[""])

    def test_full_path_python_basename(self, mgr):
        rec = mgr.add_server(name="s",
                             command=r"C:\Python312\python.exe",
                             args=["-m", "pkg"])
        assert rec["command"].endswith("python.exe")
