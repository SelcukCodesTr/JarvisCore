"""MCP istemcisi testleri — gerçek stdio JSON-RPC ile sahte sunucu."""

import json
import sys
import textwrap

import pytest

from jarviscore.core.mcp import MCPManager, MCPConnection

FAKE_SERVER = textwrap.dedent('''
    import json, sys
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except Exception:
            continue
        rid, method = msg.get("id"), msg.get("method")
        if method == "initialize":
            res = {"protocolVersion": "2024-11-05",
                   "capabilities": {"tools": {}},
                   "serverInfo": {"name": "fake", "version": "0"}}
        elif method == "tools/list":
            res = {"tools": [{"name": "echo",
                              "description": "Metni geri verir",
                              "inputSchema": {"type": "object"}},
                             {"name": "fail",
                              "description": "Hata verir",
                              "inputSchema": {"type": "object"}}]}
        elif method == "tools/call":
            name = msg.get("params", {}).get("name")
            if name == "echo":
                res = {"content": [{"type": "text",
                                    "text": "echo:" + json.dumps(
                                        msg.get("params", {})
                                        .get("arguments", {}))}]}
            else:
                res = {"content": [{"type": "text", "text": "patladı"}],
                       "isError": True}
        else:
            res = {}
        if rid is not None:
            sys.stdout.write(json.dumps(
                {"jsonrpc": "2.0", "id": rid, "result": res}) + "\\n")
            sys.stdout.flush()
''')


@pytest.fixture
def manager(tmp_path):
    script = tmp_path / "fake_mcp.py"
    script.write_text(FAKE_SERVER, encoding="utf-8")
    m = MCPManager(tmp_path / "mcp.json")
    m.add_server(name="fake", command=sys.executable, args=[str(script)])
    yield m
    m.shutdown()


class TestRegistry:
    def test_add_list_remove(self, tmp_path):
        m = MCPManager(tmp_path / "m.json")
        rec = m.add_server(name="Test Sunucu!", command="cmd",
                           args=["/c", "echo"])
        assert rec["id"] == "test-sunucu"
        assert m.list_servers()[0]["enabled"] is True
        assert m.remove_server(rec["id"])
        assert m.list_servers() == []

    def test_id_dedup(self, tmp_path):
        m = MCPManager(tmp_path / "m.json")
        m.add_server(name="srv", command="a")
        rec = m.add_server(name="srv", command="b")
        assert rec["id"] == "srv-2"

    def test_disable_hides(self, tmp_path):
        m = MCPManager(tmp_path / "m.json")
        rec = m.add_server(name="x", command="a")
        assert m.set_enabled(rec["id"], False)
        assert m.list_servers()[0]["enabled"] is False


class TestProtocol:
    def test_initialize_and_tools(self, manager):
        tools = manager.all_tools(refresh=True)
        names = {t["name"] for t in tools}
        assert names == {"echo", "fail"}
        assert tools[0]["server"] == "fake"

    def test_call_echo(self, manager):
        manager.all_tools(refresh=True)
        res = manager.call("fake", "echo", {"text": "merhaba"})
        assert res["ok"] is True
        text = res["result"]["content"][0]["text"]
        assert "merhaba" in text

    def test_call_error_tool(self, manager):
        manager.all_tools(refresh=True)
        res = manager.call("fake", "fail")
        assert res["ok"] is True           # protokol başarılı
        assert res["result"].get("isError") is True

    def test_call_unknown_server(self, manager):
        res = manager.call("yok", "echo")
        assert res["ok"] is False

    def test_describe_for_prompt(self, manager):
        manager.all_tools(refresh=True)
        txt = manager.describe_for_prompt()
        assert "mcp:fake:echo" in txt

    def test_dead_server_recovers(self, manager):
        manager.all_tools(refresh=True)
        conn = manager._conns["fake"]
        conn.close()                        # süreç öldü
        res = manager.call("fake", "echo", {})
        assert res["ok"] is True             # yeniden spawn + çağrı


class TestProbe:
    def test_probe_ok(self, manager):
        res = manager.probe("fake", timeout=10)
        assert res["ok"] is True
        assert res["tools"] == 2
        assert "echo" in res["tool_names"]
        # status() probe sonucunu taşır
        st = manager.status()[0]
        assert st["probe"]["ok"] is True

    def test_probe_dead_command(self, tmp_path):
        m = MCPManager(tmp_path / "m.json")
        rec = m.add_server(name="bozuk", command="boyle-bir-komut-yok-xyz")
        res = m.probe(rec["id"], timeout=5)
        assert res["ok"] is False
        assert res["error"]
        assert m.status()[0]["probe"]["ok"] is False

    def test_probe_missing(self, manager):
        res = manager.probe("yok-boyle-id")
        assert res["ok"] is False and res["missing"] is True
