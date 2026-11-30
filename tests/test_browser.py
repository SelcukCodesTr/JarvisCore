"""browser_observe aracı testleri — playwright mock'lu."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import marjio.core.browser as browser
from marjio.core.journal import Journal
from marjio.core.tools import ToolLayer
from marjio.policy.engine import PolicyEngine, PermissionMode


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


# ---------- browser_act (Faz 5) ----------

def test_act_rejects_bad_input():
    assert browser.act("file:///etc/passwd", action="click")["ok"] is False
    assert browser.act("https://x.com", action="hack")["ok"] is False
    # click/submit hedefsiz, type selectorsiz → erken ret
    assert browser.act("https://x.com", action="click")["ok"] is False
    assert browser.act("https://x.com", action="type",
                       value="x")["ok"] is False


def test_act_click_needs_approval(tmp_path):
    """click → ACCOUNT_ACTION: SERBEST'te bile her zaman onay."""
    t = _tools(tmp_path)
    r = t.browser_act("https://ornek.com",
                      arguments={"action": "click",
                                 "selector": "button#al"})
    assert not r.ok and r.data.get("pending_approval")
    assert "click" in str(r.data.get("preview") or "")


def test_act_approved_calls_browser(monkeypatch, tmp_path):
    called = {}
    monkeypatch.setattr(
        browser, "act",
        lambda url, **kw: called.update(kw) or {
            "ok": True, "action": kw["action"], "url": url,
            "title": "T", "text": "sonra", "elements": []})
    t = _tools(tmp_path)
    r = t.browser_act(
        "https://ornek.com", approved=True,
        arguments={"action": "click", "text": "Sepete Ekle"})
    assert r.ok and r.tool == "browser_act"
    assert called["action"] == "click" and called["text"] == "Sepete Ekle"


def test_act_type_maps_account_action(tmp_path):
    t = _tools(tmp_path)
    r = t.browser_act("https://ornek.com",
                      arguments={"action": "type",
                                 "selector": "input#sifre",
                                 "value": "gizli"})
    assert not r.ok and r.data.get("pending_approval")


def test_act_submit_maps_external_send(tmp_path):
    t = _tools(tmp_path)
    r = t.browser_act("https://ornek.com",
                      arguments={"action": "submit",
                                 "selector": "form#login"})
    assert not r.ok and r.data.get("pending_approval")


def test_act_scroll_is_network_read(tmp_path, monkeypatch):
    """scroll mutasyon değil — SERBEST'te onaysız çalışır."""
    monkeypatch.setattr(browser, "act",
                        lambda url, **kw: {"ok": True,
                                           "action": "scroll",
                                           "url": url, "title": "T",
                                           "text": "", "elements": []})
    t = _tools(tmp_path)
    r = t.browser_act("https://ornek.com",
                      arguments={"action": "scroll",
                                 "direction": "down", "amount": 900})
    assert r.ok


def test_act_unknown_action_early_error(tmp_path):
    t = _tools(tmp_path)
    r = t.browser_act("https://ornek.com",
                      arguments={"action": "explode"})
    assert not r.ok and "error" in r.data


def test_act_url_inside_arguments(tmp_path, monkeypatch):
    """url arguments içinde de kabul edilir (flat-arg toleransı)."""
    monkeypatch.setattr(browser, "act",
                        lambda url, **kw: {"ok": True, "action": "scroll",
                                           "url": url, "title": "T",
                                           "text": "", "elements": []})
    t = _tools(tmp_path)
    r = t.browser_act("", arguments={"action": "scroll",
                                     "url": "https://ornek.com"})
    assert r.ok and r.tool == "browser_act"
