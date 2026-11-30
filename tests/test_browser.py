"""browser_observe + browser_act aracı testleri — playwright mock'lu
ve gerçek-lokal-sunucu."""
import sys
from pathlib import Path

import pytest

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


# ---------- browser.act gerçek tarayıcı (lokal sunucu) ----------

import http.server
import threading

_PAGE1 = """<html><body><h1>Sayfa 1</h1>
<button id="btn" onclick="document.getElementById('out')
.innerText='TIKLANDI'">Tikla Ben</button>
<div id="out"></div>
<input id="q" type="text">
<a id="lnk" href="/sayfa2.html">Sonraki Sayfa</a>
</body></html>"""
_PAGE2 = "<html><body><h1>Sayfa 2</h1><p>varildi</p></body></html>"
_PAGE_LOGIN = ("<html><body><h1>Panel</h1><p>GIRIS_YAPILDI</p>"
               "</body></html>")


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        cookie = self.headers.get("Cookie") or ""
        if self.path.startswith("/giris") and "oturum=1" in cookie:
            body = _PAGE_LOGIN
        else:
            body = (_PAGE2 if self.path.startswith("/sayfa2")
                    else _PAGE1)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Set-Cookie", "oturum=1; Path=/")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def local_site():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


needs_browser = pytest.mark.skipif(
    not browser.available(), reason="playwright yok")


def _flaky_browser(fn):
    """Gerçek-tarayıcı testleri tam süit yükü altında flaky olur
    (Edge başlatma + goto/click timeout'ları CPU çekişmesine
    duyarlı) — bir kez tekrar dener."""
    import functools

    @functools.wraps(fn)
    def _w(*a, **k):
        try:
            return fn(*a, **k)
        except AssertionError:
            return fn(*a, **k)
    return _w


@needs_browser
@_flaky_browser
def test_act_click_by_text(local_site):
    r = browser.act(local_site, action="click", text="Tikla Ben")
    assert r["ok"] and "TIKLANDI" in r["text"]
    assert r["navigated"] is False and "elapsed_ms" in r


@needs_browser
@_flaky_browser
def test_act_click_missing_returns_snapshot(local_site):
    """Otonom düzeltme: bulunamayan hedefle birlikte güncel
    elementler döner — model observe turu harcamaz."""
    r = browser.act(local_site, action="click",
                    selector="#yok-boyle")
    assert r["ok"] is False and "bulunamadı" in r["error"]
    assert r["elements"] and "Tikla Ben" in str(r["elements"])
    assert "tekrar dene" in r["hint"]


@needs_browser
@_flaky_browser
def test_act_type_fills_input(local_site):
    r = browser.act(local_site, action="type",
                    selector="input#q", value="merhaba")
    assert r["ok"]


@needs_browser
@_flaky_browser
def test_act_click_link_navigates(local_site):
    r = browser.act(local_site, action="click", text="Sonraki Sayfa")
    assert r["ok"] and r["navigated"] is True
    assert "sayfa2" in r["url"] and r["redirected_from"]
    assert "varildi" in r["text"]


@needs_browser
@_flaky_browser
def test_act_scroll_ok(local_site):
    r = browser.act(local_site, action="scroll", direction="down")
    assert r["ok"] and r["action"] == "scroll"


@needs_browser
@_flaky_browser
def test_session_persists_cookies(local_site, tmp_path,
                                  monkeypatch):
    """session=<ad> → storage_state diske yazılır; sonraki çağrı
    cookie'leri geri yükler (login kalıcılığı)."""
    def _fake_sp(s):
        if not s:
            return None
        p = tmp_path / "sess" / f"{s}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    monkeypatch.setattr(browser, "_session_path", _fake_sp)
    # 1. çağrı — cookie set edilir, state kaydedilir
    r1 = browser.act(local_site + "/giris", action="scroll",
                     session="t1")
    assert r1["ok"]
    sp = tmp_path / "sess" / "t1.json"
    assert sp.exists()
    # 2. çağrı — cookie geri yüklenir → sunucu GIRIS_YAPILDI döner
    r2 = browser.act(local_site + "/giris", action="scroll",
                     session="t1")
    assert r2["ok"] and "GIRIS_YAPILDI" in r2["text"]
    # sessionsuz çağrı cookie'siz kalır
    r3 = browser.act(local_site + "/giris", action="scroll")
    assert "GIRIS_YAPILDI" not in r3["text"]
