"""Headless tarayıcı gözlemcisi — JS'li sayfaları metne çevirir.

Playwright + sistem Edge/Chrome (channel) kullanır; tarayıcı binary'si
indirilmez. `observe()` sayfayı açar, temel metni ve etkileşimli
elementleri (link, buton, input) döndürür. Ağır işler için timeout
korumalı; lazy import — playwright yoksa temiz hata döner.
"""

from __future__ import annotations

import re
from typing import Any

from jarviscore.policy.model import Action, ActionType

MAX_TEXT = 12000
MAX_ELEMENTS = 120


def available() -> bool:
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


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
                browser = pw.chromium.launch(channel="msedge", headless=True)
            except Exception:
                browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                # S29/F1 — yönlendirmeler dahil her isteği yeniden politika
                # kapısından geçir; ilk URL temiz olsa bile finans sitesine
                # yönlenen bir zincir engellenir.
                if engine is not None:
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
                page.goto(url, timeout=timeout_ms,
                          wait_until="domcontentloaded")
                if engine is not None:
                    decision = engine.evaluate(Action(
                        type=ActionType.NETWORK_READ,
                        url=page.url, approved=approved))
                    if not decision.allowed:
                        return {"ok": False, "error":
                                f"Yönlendirme engellendi: {decision.reason}"}
                page.wait_for_timeout(wait_ms)
                title = page.title()
                text = page.evaluate(
                    "() => document.body ? document.body.innerText : ''")
                els = page.evaluate("""() => {
                  const out = [];
                  document.querySelectorAll('a,button,input,select,textarea')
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
                    "ok": True, "title": title, "url": page.url,
                    "text": (text or "")[:MAX_TEXT],
                    "text_truncated": len(text or "") > MAX_TEXT,
                    "elements": els,
                }
            finally:
                browser.close()
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}
