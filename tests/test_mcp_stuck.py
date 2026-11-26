"""MCP tıkanma analizi + katalog kurulumu testleri (v2.2.20)."""

import json
import time

import pytest

from jarviscore.core import mcp as mcp_mod
from jarviscore.core.mcp import (MCP_CATALOG, MCPManager, catalog,
                                 install_catalog, stuck_analysis)


@pytest.fixture
def manager(tmp_path, monkeypatch):
    m = MCPManager(tmp_path / "mcp.json")
    monkeypatch.setattr(mcp_mod, "mcp", m)
    yield m


class TestCatalog:
    def test_catalog_lists_entries(self, manager):
        items = catalog()
        assert len(items) >= 5
        ids = {i["id"] for i in items}
        assert {"fetch", "sqlite", "time"} <= ids

    def test_installed_flag(self, manager):
        manager.add_server(name="Fetch — web sayfası çekme",
                           command="python", args=["-m", "x"])
        items = {i["id"]: i for i in catalog()}
        assert items["fetch"]["installed"] is True
        assert items["time"]["installed"] is False

    def test_requires_vars(self, manager):
        with pytest.raises(ValueError, match="db"):
            install_catalog("sqlite")
        res = install_catalog("sqlite", vars={"db": "C:\\x\\a.db"})
        assert res["ok"]
        srv = manager.list_servers()[-1]
        assert "--db-path" in srv["args"]
        assert "C:\\x\\a.db" in srv["args"]

    def test_unknown_id(self, manager):
        with pytest.raises(KeyError):
            install_catalog("yok-boyle")

    def test_node_runtime_missing(self, manager, monkeypatch):
        # _find_node PATH dışında kurulum köklerine de bakar —
        # test makinesinde node kurulu olabilir, fonksiyonu sustur.
        monkeypatch.setattr(mcp_mod, "_find_node", lambda: None)
        with pytest.raises(ValueError, match="Node"):
            install_catalog("memory")

    def test_node_uses_resolved_command(self, manager, monkeypatch):
        # Regresyon: node tabanlı adaylarda add_server'a "npx" değil
        # çözümlenmiş node.exe + npx-cli.js argümanları geçmeli.
        monkeypatch.setattr(mcp_mod, "_find_node", lambda: {
            "node": "C:\\node\\node.exe",
            "npx": "C:\\node\\node_modules\\npm\\bin\\npx-cli.js"})
        res = install_catalog("memory")
        assert res["ok"]
        srv = manager.list_servers()[-1]
        assert srv["command"] == "C:\\node\\node.exe"
        assert srv["args"][0].endswith("npx-cli.js")


class TestStuckAnalysis:
    def test_empty_journal(self, manager):
        out = stuck_analysis(hours=24, entries=iter([]))
        assert out["signals"] == []
        assert out["suggestions"]

    def test_error_clustering(self, manager, monkeypatch):
        entries = [
            {"ts": time.time(), "kind": "tool",
             "summary": "Komut çalıştı: pip install foo123 hata verdi"},
            {"ts": time.time(), "kind": "tool",
             "summary": "Komut çalıştı: pip install bar456 hata verdi"},
            {"ts": time.time() - 100000, "kind": "tool",
             "summary": "eski kayıt — pencere dışı"},
        ]
        out = stuck_analysis(hours=1, entries=iter(entries))
        assert len(out["signals"]) == 1
        assert out["signals"][0]["count"] == 2
        assert "<t>" in out["signals"][0]["sig"]  # token'lar maskelendi

    def test_chat_keyword_scoring(self, manager, monkeypatch):
        entries = [
            {"ts": time.time(), "kind": "chat",
             "summary": "web sitesinden fiyat araştır"},
            {"ts": time.time(), "kind": "chat",
             "summary": "bu siteyi fetch et"},
        ]
        out = stuck_analysis(hours=24, entries=iter(entries))
        sugg = {s["id"]: s for s in out["suggestions"]}
        assert sugg["fetch"]["score"] > 0
        assert sugg["fetch"]["chat_hits"] >= 2
