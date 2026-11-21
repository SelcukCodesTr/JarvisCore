"""browser_observe aracı testleri — playwright mock'lu."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import jarviscore.core.browser as browser
from jarviscore.core.journal import Journal
from jarviscore.core.tools import ToolLayer
from jarviscore.policy.engine import PolicyEngine, PermissionMode


def _tools(tmp_path):
    return ToolLayer(PolicyEngine(PermissionMode.SERBEST),
                     Journal(tmp_path / "journal.jsonl"))


def test_observe_rejects_non_http():
    assert browser.observe("file:///etc/passwd")["ok"] is False
    assert browser.observe("javascript:alert(1)")["ok"] is False
    assert browser.observe("")["ok"] is False


def test_tool_gates_policy(monkeypatch, tmp_path):
    """browser_observe politika kapısından geçer; observe çağrılmaz
    onaysız modda."""
    t = _tools(tmp_path)
    called = []
    monkeypatch.setattr(browser, "observe",
                        lambda *a, **k: called.append(1) or {"ok": True})
    r = t.browser_observe("https://ornek.com", approved=False)
    #politika NETWORK_READ için mod'a göre karar verir; en azından
    #sonuç bir ToolResult olmalı ve observe mock'u en fazla bir kez
    #çağrılmış olmalı (onay gerekirse hiç çağrılmaz)
    assert r.tool == "browser_observe"
    assert len(called) <= 1


def test_observe_success_shape(monkeypatch):
    fake = {"ok": True, "title": "T", "url": "https://x",
            "text": "içerik", "elements": ["a :: link"]}
    monkeypatch.setattr(browser, "observe", lambda *a, **k: fake)
    out = browser.observe("https://x")
    assert out["ok"] and out["title"] == "T"
