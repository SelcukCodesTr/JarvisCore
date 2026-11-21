"""Gerçek MCP sunucusuyla e2e test — tools/mcp/jarvis_mcp_server.py."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from jarviscore.core.mcp import MCPManager

SERVER = ROOT / "tools" / "mcp" / "jarvis_mcp_server.py"


def _mgr(tmp_path):
    m = MCPManager(tmp_path / "mcp.json")
    rec = m.add_server(name="ornek", command=sys.executable,
                       args=[str(SERVER)])
    return m, rec["id"]


def test_real_server_lists_tools(tmp_path):
    m, sid = _mgr(tmp_path)
    tools = m.all_tools(refresh=True)
    names = {t["name"] for t in tools}
    assert {"echo", "current_time", "word_count", "new_uuid"} <= names
    m.shutdown()


def test_real_server_call_echo(tmp_path):
    m, sid = _mgr(tmp_path)
    res = m.call(sid, "echo", {"text": "merhaba dünya"})
    assert res["ok"]
    content = res["result"]["content"][0]["text"]
    assert content == "merhaba dünya"
    m.shutdown()


def test_real_server_word_count(tmp_path):
    m, sid = _mgr(tmp_path)
    res = m.call(sid, "word_count", {"text": "bir iki üç dört"})
    assert res["ok"]
    assert res["result"]["content"][0]["text"] == "4"
    m.shutdown()


def test_real_server_unknown_tool(tmp_path):
    m, sid = _mgr(tmp_path)
    res = m.call(sid, "olmayan_arac", {})
    assert res["ok"]
    assert res["result"].get("isError")
    m.shutdown()
