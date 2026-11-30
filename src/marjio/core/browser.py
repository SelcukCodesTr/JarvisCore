"""Headless tarayıcı — sayfa gözlemcisi + onaylı eylem (Faz 5).

Playwright + sistem Edge/Chrome (channel) kullanır; tarayıcı binary'si
indirilmez. `observe()` sayfayı açıp metin + etkileşimli elementleri
döndürür. `act()` tek bir eylem uygular (click/type/submit/scroll)
ve sonrası durum anlık görüntüsünü döndürür — her çağrı bağımsız
oturumdur (sayfa kalıcı değil); model observe→act→observe akışıyla
ilerler.

Güvenlik: her ağ isteği `engine` politika kapısından geçer
(NETWORK_READ); eylemin kendisi ToolLayer'da ActionType'a çevrilip
ayrı kapılanır (click/type→ACCOUNT_ACTION, submit→EXTERNAL_SEND,
scroll→NETWORK_READ). Yalnız http/https URL.
"""

from __future__ import annotations

import re
from typing import Any

from marjio.policy.model import Action, ActionType

MAX_TEXT = 12000
MAX_ELEMENTS = 120
MAX_ACT_TEXT = 4000

_ACTIONS = ("click", "type", "submit", "scroll")
_SCROLL_DIRS = {
    "down": (0, 600), "up": (0, -600),
    "right": (600, 0), "left": (-600, 0),
}


def available() -> bool:
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


def _launch(pw):
    try:
        return pw.chromium.launch(channel="msedge", headless=True)
    except Exception:
        return pw.chromium.launch(headless=True)


def _route_policy(page, engine, approved: bool) -> None:
    """S29/F1 — yönlendirmeler dahil her isteği politika kapısından
    geçir; finans/sistem zincirleri observe'da da act'te de kesilir."""
    if engine is None:
        return

    def _policy_route(route):
        try:
            decision = engine.evaluate(Action(
                type=ActionType.NETWORK_READ,
                url=route.request.url, approved=approved))
            if decision.allowed:
                route.continue_()
            else:
                route.abort()
        except Exception:
            route.abort()
    page.route("**/*", _policy_route)


def _check_final_url(page, engine, approved: bool) -> str | None:
    """Sayfa yönlendirme sonrası politikayı tekrar denetle; ihlal varsa
    hata metni döner."""
    if engine is None:
        return None
    decision = engine.evaluate(Action(
        type=ActionType.NETWORK_READ,
        url=page.url, approved=approved))
    if not decision.allowed:
        return f"Yönlendirme engellendi: {decision.reason}"
    return None


def _snapshot(page, text_cap: int) -> dict[str, Any]:
    """Sayfanın mevcut durum anlık görüntüsü (observe/act ortak)."""
    title = page.title()
    text = page.evaluate(
        "() => document.body ? document.body.innerText : ''")
    els = page.evaluate("""() => {
      const out = [];
      document.querySelectorAll('a,button,input,select,textarea,' +
        '[role=button],[role=link]')
        .forEach(el => {
          const t = (el.innerText || el.value ||
                     el.getAttribute('aria-label') ||
                     el.placeholder || el.name || '').trim();
          const tag = el.tagName.toLowerCase();
          const href = el.href || '';
          if (t || href) out.push(
            tag + (href ? ' ' + href.slice(0,120) : '') +
            ' :: ' + t.slice(0,80));
        });
      return out.slice(0, %d);
    }""" % MAX_ELEMENTS)
    return {
        "title": title, "url": page.url,
        "text": (text or "")[:text_cap],
        "text_truncated": len(text or "") > text_cap,
        "elements": els,
    }


def _open_page(pw, url: str, *, timeout_ms: int, wait_ms: int,
               engine: Any, approved: bool):
    """Tarayıcıyı aç, politikalı rotayla url'e git, wait_ms bekle.
    (browser, page) veya (None, error-dict) döner."""
    browser = _launch(pw)
    page = browser.new_page()
    _route_policy(page, engine, approved)
    page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
    blocked = _check_final_url(page, engine, approved)
    if blocked:
        browser.close()
        return None, {"ok": False, "error": blocked}
    page.wait_for_timeout(wait_ms)
    return (browser, page), None


def observe(url: str, *, timeout_ms: int = 20000, wait_ms: int = 1500,
            engine: Any = None, approved: bool = False) -> dict[str, Any]:
    """URL'yi headless açar; {title, url, text, elements, truncated}
    döndürür. Playwright yoksa ok=False + error."""
    if not url or not re.match(r"^https?://", url):
        return {"ok": False, "error": "Yalnızca http/https URL desteklenir"}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"ok": False,
                "error": "playwright kurulu değil (pip install playwright)"}

    try:
        with sync_playwright() as pw:
            try:
                opened, err = _open_page(
                    pw, url, timeout_ms=timeout_ms, wait_ms=wait_ms,
                    engine=engine, approved=approved)
            except Exception as e:
                return {"ok": False,
                        "error": f"{type(e).__name__}: {e}"[:400]}
            if err:
                return err
            browser, page = opened
            try:
                snap = _snapshot(page, MAX_TEXT)
                return {"ok": True, **snap}
            finally:
                browser.close()
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}


def _resolve_target(page, selector: str, text: str) -> Any:
    """selector (CSS) veya görünen metinle element bul.
    Bulunamazsa None."""
    sel = (selector or "").strip()
    if sel:
        loc = page.locator(sel).first
        if loc.count() > 0:
            return loc
    txt = (text or "").strip()
    if txt:
        # Görünür metinle eşleşme — strict=False ilk eşleşmeyi alır
        loc = page.get_by_text(txt, exact=False).first
        try:
            if loc.count() > 0:
                return loc
        except Exception:
            pass
    return None


def act(url: str, *, action: str, selector: str = "", text: str = "",
        value: str = "", direction: str = "down", amount: int = 0,
        timeout_ms: int = 20000, wait_ms: int = 1200,
        engine: Any = None, approved: bool = False) -> dict[str, Any]:
    """Sayfada tek eylem uygular; sonrası anlık görüntüsü döner.

    action: click|type|submit|scroll. click/submit element seçimi
    selector (CSS) veya text (görünen metin) ile; type yalnız
    selector ile (input doldurma). scroll yön + opsiyonel px.
    """
    if not url or not re.match(r"^https?://", url):
        return {"ok": False, "error": "Yalnızca http/https URL desteklenir"}
    action = (action or "").strip().lower()
    if action not in _ACTIONS:
        return {"ok": False,
                "error": f"Bilinmeyen action: {action!r} — "
                         "click|type|submit|scroll kullan."}
    if action in ("click", "submit") and not (selector or text):
        return {"ok": False,
                "error": "click/submit için selector veya text gerekli "
                         "(önce browser_observe ile elementleri gör)."}
    if action == "type" and not selector:
        return {"ok": False,
                "error": "type için CSS selector gerekli "
                         "(input#id, input[name=..] gibi; önce "
                         "browser_observe ile elementleri gör)."}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"ok": False,
                "error": "playwright kurulu değil (pip install playwright)"}

    try:
        with sync_playwright() as pw:
            try:
                opened, err = _open_page(
                    pw, url, timeout_ms=timeout_ms, wait_ms=wait_ms,
                    engine=engine, approved=approved)
            except Exception as e:
                return {"ok": False,
                        "error": f"{type(e).__name__}: {e}"[:400]}
            if err:
                return err
            browser, page = opened
            try:
                detail = ""
                if action in ("click", "submit"):
                    loc = _resolve_target(page, selector, text)
                    if loc is None:
                        return {"ok": False, "action": action,
                                "url": page.url,
                                "error": "Hedef element bulunamadı — "
                                         "selector/metin uyuşmadı; "
                                         "browser_observe ile güncel "
                                         "elementleri kontrol et."}
                    detail = (selector or text or "")[:120]
                    loc.click(timeout=5000)
                elif action == "type":
                    loc = _resolve_target(page, selector, "")
                    if loc is None:
                        return {"ok": False, "action": action,
                                "url": page.url,
                                "error": f"Selector bulunamadı: "
                                         f"{selector!r}"}
                    detail = f"{selector} ← {value[:40]!r}"
                    loc.fill(value or "", timeout=5000)
                else:  # scroll
                    dx, dy = _SCROLL_DIRS.get(
                        direction, _SCROLL_DIRS["down"])
                    px = int(amount) if amount else 600
                    page.mouse.wheel(dx * px, dy * px)
                    detail = f"{direction} {px}px"
                page.wait_for_timeout(600)
                snap = _snapshot(page, MAX_ACT_TEXT)
                return {"ok": True, "action": action, "detail": detail,
                        **snap}
            finally:
                browser.close()
    except Exception as e:
        return {"ok": False, "action": action,
                "error": f"{type(e).__name__}: {e}"[:400]}
