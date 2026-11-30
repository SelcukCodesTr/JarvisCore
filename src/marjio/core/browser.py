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

import json
import re
import time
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

# İki-parçalı TLD'ler — site karşılaştırmasında 3 etiket sayılır
_SLD = {"co.uk", "org.uk", "ac.uk", "gov.uk", "com.tr", "org.tr",
        "net.tr", "gov.tr", "com.au", "co.jp", "or.jp", "com.br",
        "co.in", "com.cn", "co.kr", "com.mx"}


def _site(url: str) -> str:
    """URL → kabaca site anahtarı (son 2 etiket; bileşik TLD'de 3).
    Telemetri için yeterli — public-suffix listesi değil."""
    try:
        from urllib.parse import urlparse
        host = (urlparse(url or "").hostname or "").lower()
    except Exception:
        return ""
    parts = [p for p in host.split(".") if p]
    if len(parts) <= 2:
        return host
    tail = ".".join(parts[-2:])
    if tail in _SLD and len(parts) >= 3:
        return ".".join(parts[-3:])
    return tail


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
      const SEL = 'a,button,input,select,textarea,' +
        '[role=button],[role=link]';
      const walk = (root) => {
        root.querySelectorAll(SEL).forEach(el => {
          const t = (el.innerText || el.value ||
                     el.getAttribute('aria-label') ||
                     el.placeholder || el.name || '').trim();
          const tag = el.tagName.toLowerCase();
          const href = el.href || '';
          if (t || href) out.push(
            tag + (href ? ' ' + href.slice(0,120) : '') +
            ' :: ' + t.slice(0,80));
        });
        // Shadow DOM köklerini de gez — component kütüphanelerinde
        // butonlar/input'lar shadowRoot içinde kalır
        root.querySelectorAll('*').forEach(el => {
          if (el.shadowRoot) walk(el.shadowRoot);
        });
      };
      walk(document);
      return out.slice(0, %d);
    }""" % MAX_ELEMENTS)
    # iframe'ler — aynı-origin frame'lerin metni okunur; çapraz
    # kaynaklılar sadece url/title döner (erişim denemesi güvenli)
    frames = []
    for fr in list(page.frames)[1:6]:
        try:
            ft = fr.evaluate(
                "() => document.body ? "
                "document.body.innerText.slice(0,300) : ''")
            frames.append({"url": fr.url, "title": fr.title(),
                           "text": ft or ""})
        except Exception:
            frames.append({"url": fr.url, "title": "",
                           "text": "(çapraz-kaynak — erişilemedi)"})
    return {
        "title": title, "url": page.url,
        "text": (text or "")[:text_cap],
        "text_truncated": len(text or "") > text_cap,
        "elements": els,
        "frames": frames,
    }


def _session_path(session: str) -> "Path | None":
    """Oturum adı → storage_state dosyası. Cookie'ler data/ altında
    (gitignore'lu); isim sanitize edilir."""
    from pathlib import Path
    name = re.sub(r"[^a-zA-Z0-9_-]", "_",
                  (session or "").strip())[:60]
    if not name:
        return None
    d = Path(__file__).resolve().parents[3] / "data" / "browser_sessions"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d / f"{name}.json"


def _load_session_state(sp: "Path") -> dict | None:
    """storage_state dosyasını oku — `dpapi:` önekliyse çöz,
    düz JSON ise olduğu gibi döndür (eski oturumlarla uyum).
    Çözülemeyen/bozuk dosya → None (oturum atlanır, gezinme
    bozulmaz; sır asla yanlış dosyaya yazılmaz)."""
    try:
        raw = sp.read_text(encoding="utf-8")
    except Exception:
        return None
    try:
        if raw.lstrip().startswith("dpapi:"):
            from marjio.core import dpapi
            raw = dpapi.unprotect(raw.strip())
        state = json.loads(raw)
        return state if isinstance(state, dict) else None
    except Exception:
        return None


def _open_page(pw, url: str, *, timeout_ms: int, wait_ms: int,
               engine: Any, approved: bool,
               session: str | None = None):
    """Tarayıcıyı aç, politikalı rotayla url'e git, wait_ms bekle.
    (browser, context, page) veya (None, error-dict) döner.
    session verilirse storage_state'ten cookie'ler yüklenir —
    login gibi çok-adımlı akışlar oturumlar arası kalıcı olur."""
    browser = _launch(pw)
    sp = _session_path(session) if session else None
    ctx_kw = {}
    if sp is not None and sp.exists():
        state = _load_session_state(sp)
        if state is not None:
            ctx_kw["storage_state"] = state
    context = browser.new_context(**ctx_kw)
    page = context.new_page()
    _route_policy(page, engine, approved)
    page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
    blocked = _check_final_url(page, engine, approved)
    if blocked:
        browser.close()
        return None, {"ok": False, "error": blocked}
    page.wait_for_timeout(wait_ms)
    return (browser, context, page), None


def _save_session(context, session: str | None) -> None:
    """storage_state'i diske yaz — bir sonraki çağrı cookie'leri
    geri yükler (login kalıcılığı). DPAPI ile şifrelenir: dosya
    `dpapi:` önekli Base64 taşır, düz cookie diskte durmaz
    (Windows dışında/eski düz dosyalar okunmaya devam eder)."""
    if not session:
        return
    sp = _session_path(session)
    if sp is None:
        return
    try:
        state = context.storage_state()
        from marjio.core import dpapi
        payload = dpapi.protect(
            json.dumps(state, ensure_ascii=False))
        sp.write_text(payload, encoding="utf-8")
    except Exception:
        pass


def _maybe_shot(page, shot: bool) -> str:
    """İstenirse PNG ekran görüntüsü → data/browser_shots/;
    göreli yol döner (boş = çekilmedi)."""
    if not shot:
        return ""
    try:
        from pathlib import Path
        d = (Path(__file__).resolve().parents[3]
             / "data" / "browser_shots")
        d.mkdir(parents=True, exist_ok=True)
        name = (time.strftime("%Y%m%d-%H%M%S") + "-"
                + f"{int(time.time() * 1000) % 100000:05d}.png")
        page.screenshot(path=str(d / name), full_page=False)
        return f"browser_shots/{name}"
    except Exception:
        return ""


def _pw_thread(fn, timeout_s: float):
    """sync_playwright() çağrısını ayrı thread'de çalıştırır.

    Playwright sync API, aynı thread'de ikinci bir context açılmasını
    reddeder (çağrılar arasında loop'u 'running' işaretler —
    'inside the asyncio loop' hatası). e2e suite'i gibi uzun-ömürlü
    bir playwright context'i açıkken browser.observe/act'in
    çağrıldığı senaryoda (testler, uzun süren agent turları)
    observe/act sessizce hata veriyordu. Thread başına temiz
    event-loop state'i garanti eder."""
    import queue
    import threading
    q: "queue.Queue" = queue.Queue(maxsize=1)

    def _w():
        try:
            q.put((True, fn()))
        except Exception as e:  # noqa: BLE001
            q.put((False, e))

    t = threading.Thread(target=_w, daemon=True,
                         name="marjio-browser-pw")
    t.start()
    t.join(timeout=timeout_s)
    if t.is_alive():
        return {"ok": False,
                "error": "Tarayıcı zaman aşımına uğradı "
                         f"({int(timeout_s)}sn)"}
    ok, res = q.get()
    if not ok:
        raise res
    return res


def observe(url: str, *, timeout_ms: int = 20000, wait_ms: int = 1500,
            engine: Any = None, approved: bool = False,
            session: str | None = None,
            shot: bool = False) -> dict[str, Any]:
    """URL'yi headless açar; {title, url, text, elements, truncated}
    döndürür. Playwright yoksa ok=False + error. session verilirse
    kayıtlı cookie'lerle açılır (login'li sayfa gözlemi)."""
    if not url or not re.match(r"^https?://", url):
        return {"ok": False, "error": "Yalnızca http/https URL desteklenir"}
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError:
        return {"ok": False,
                "error": "playwright kurulu değil (pip install playwright)"}
    return _pw_thread(
        lambda: _observe_pw(url, timeout_ms=timeout_ms,
                            wait_ms=wait_ms, engine=engine,
                            approved=approved, session=session,
                            shot=shot),
        timeout_s=max(90.0, timeout_ms / 1000 * 3 + 30))


def _observe_pw(url: str, *, timeout_ms: int, wait_ms: int,
                engine: Any, approved: bool, session: str | None,
                shot: bool) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as pw:
            try:
                opened, err = _open_page(
                    pw, url, timeout_ms=timeout_ms, wait_ms=wait_ms,
                    engine=engine, approved=approved, session=session)
            except Exception as e:
                return {"ok": False,
                        "error": f"{type(e).__name__}: {e}"[:400]}
            if err:
                return err
            browser, context, page = opened
            try:
                snap = _snapshot(page, MAX_TEXT)
                pic = _maybe_shot(page, shot)
                _save_session(context, session)
                return {"ok": True, **snap,
                        **({"screenshot": pic} if pic else {})}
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
        engine: Any = None, approved: bool = False,
        session: str | None = None,
        shot: bool = False) -> dict[str, Any]:
    """Sayfada tek eylem uygular; sonrası anlık görüntüsü döner.

    action: click|type|submit|scroll. click/submit element seçimi
    selector (CSS) veya text (görünen metin) ile; type yalnız
    selector ile (input doldurma). scroll yön + opsiyonel px.
    session verilirse cookie'ler data/browser_sessions/<ad>.json'a
    yazılır ve sonraki çağrılarda geri yüklenir — login akışları
    oturumlar arası çalışır.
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
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError:
        return {"ok": False,
                "error": "playwright kurulu değil (pip install playwright)"}

    return _pw_thread(
        lambda: _act_pw(url, action=action, selector=selector,
                        text=text, value=value, direction=direction,
                        amount=amount, timeout_ms=timeout_ms,
                        wait_ms=wait_ms, engine=engine,
                        approved=approved, session=session, shot=shot),
        timeout_s=max(90.0, timeout_ms / 1000 * 3 + 30))


def _act_pw(url: str, *, action: str, selector: str, text: str,
            value: str, direction: str, amount: int, timeout_ms: int,
            wait_ms: int, engine: Any, approved: bool,
            session: str | None, shot: bool) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as pw:
            try:
                opened, err = _open_page(
                    pw, url, timeout_ms=timeout_ms, wait_ms=wait_ms,
                    engine=engine, approved=approved, session=session)
            except Exception as e:
                return {"ok": False,
                        "error": f"{type(e).__name__}: {e}"[:400]}
            if err:
                return err
            browser, context, page = opened
            try:
                t_act = time.monotonic()
                start_url = page.url
                detail = ""
                if action in ("click", "submit"):
                    loc = _resolve_target(page, selector, text)
                    if loc is None:
                        # Otonom düzeltme: sayfa zaten açık — güncel
                        # element anlık görüntüsünü hatayla birlikte
                        # döndür; model observe turu harcamadan doğru
                        # selector/metni seçip tekrar dener.
                        snap = _snapshot(page, 1500)
                        return {"ok": False, "action": action,
                                "url": page.url,
                                "title": snap["title"],
                                "error": "Hedef element bulunamadı — "
                                         "selector/metin uyuşmadı.",
                                "elements": snap["elements"],
                                "text": snap["text"],
                                "hint": "Aşağıdaki güncel elementlerden "
                                        "doğru selector/metni seçip "
                                        "tekrar dene."}
                    detail = (selector or text or "")[:120]
                    loc.click(timeout=10000)
                elif action == "type":
                    loc = _resolve_target(page, selector, "")
                    if loc is None:
                        snap = _snapshot(page, 1500)
                        return {"ok": False, "action": action,
                                "url": page.url,
                                "title": snap["title"],
                                "error": f"Selector bulunamadı: "
                                         f"{selector!r}",
                                "elements": snap["elements"],
                                "text": snap["text"],
                                "hint": "Aşağıdaki güncel elementlerden "
                                        "doğru input selector'ünü seçip "
                                        "tekrar dene."}
                    detail = f"{selector} ← {value[:40]!r}"
                    loc.fill(value or "", timeout=10000)
                else:  # scroll
                    dx, dy = _SCROLL_DIRS.get(
                        direction, _SCROLL_DIRS["down"])
                    px = int(amount) if amount else 600
                    page.mouse.wheel(dx * px, dy * px)
                    detail = f"{direction} {px}px"
                page.wait_for_timeout(600)
                snap = _snapshot(page, MAX_ACT_TEXT)
                pic = _maybe_shot(page, shot)
                elapsed = int((time.monotonic() - t_act) * 1000)
                navigated = snap["url"] != start_url
                site_changed = _site(snap["url"]) != _site(start_url)
                return {"ok": True, "action": action, "detail": detail,
                        "elapsed_ms": elapsed,
                        "navigated": navigated,
                        "site_changed": site_changed,
                        "redirected_from": (start_url
                                            if navigated else ""),
                        **snap,
                        **({"screenshot": pic} if pic else {})}
            finally:
                # Oturum kalıcılığı — başarı/hata fark etmez,
                # sayfa yüklenirken set edilen cookie'ler de saklanır
                _save_session(context, session)
                browser.close()
    except Exception as e:
        return {"ok": False, "action": action,
                "error": f"{type(e).__name__}: {e}"[:400]}
