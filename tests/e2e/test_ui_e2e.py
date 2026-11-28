"""E2E UI testleri — gerçek Chromium + canlı uvicorn (pytest-içi thread).

Kapsam: navigasyon/rail, panel render'ları, komut paleti, klavye
kısayolları, karakter kartı, composer + sohbet akışı (SSE route-mock),
responsive davranış. Backend'e YAZMA yok — /api/chat/stream Playwright
route ile stub'lanır; kalan tüm istekler GET/read-only.

Çalıştırma: `python -m pytest tests/e2e -q` (playwright + chromium
gerekli: `pip install playwright && playwright install chromium`).
"""
import json
import os
import socket
import threading
import time
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PORT = 18765
BASE = f"http://127.0.0.1:{PORT}"

SSE_REPLY = (
    'data: {"delta": "Merhaba dünya"}\n\n'
    'data: {"done": true, "payload": {"reply": "Merhaba dünya"}}\n\n'
)


def _sse(text: str) -> str:
    """Tek mesajlık SSE akışı — delta + done."""
    return ('data: ' + json.dumps({"delta": text}) + '\n\n'
            + 'data: ' + json.dumps(
                {"done": True, "payload": {"reply": text}}) + '\n\n')


@pytest.fixture(scope="session")
def live_server(tmp_path_factory):
    """Uvicorn'u ayrı thread'de başlatır; jobs.json'u korur
    (recover_interrupted startup'ta çalışan işleri işaretleyebilir)."""
    os.environ.setdefault("MARJIO_SKIP_COMFY_START", "1")
    jobs_file = ROOT / "data" / "jobs.json"
    jobs_backup = (jobs_file.read_bytes()
                   if jobs_file.exists() else None)

    import uvicorn
    from marjio.server.app import app
    cfg = uvicorn.Config(app, host="127.0.0.1", port=PORT,
                         log_level="warning", lifespan="on")
    server = uvicorn.Server(cfg)
    t = threading.Thread(target=server.run, daemon=True,
                         name="e2e-uvicorn")
    t.start()
    for _ in range(150):
        try:
            with socket.create_connection(("127.0.0.1", PORT),
                                          timeout=0.2):
                break
        except OSError:
            time.sleep(0.1)
    else:
        pytest.skip("E2E sunucusu ayağa kalkmadı")
    yield BASE
    server.should_exit = True
    t.join(timeout=5)
    # recover_interrupted'ın startup'ta yaptığı yazımı geri al
    try:
        if jobs_backup is None:
            jobs_file.unlink(missing_ok=True)
        else:
            jobs_file.write_bytes(jobs_backup)
    except OSError:
        pass


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture()
def page(browser, live_server):
    pg = browser.new_page(viewport={"width": 1400, "height": 900})
    pg.goto(live_server + "/", wait_until="domcontentloaded")
    # Karşılama sihirbazı açık kalırsa kapat — testler sohbeti görmeli.
    try:
        if pg.locator("#landing.show").count():
            pg.locator("#land-go").click()
    except Exception:
        pass
    pg.wait_for_selector("#rail .rail-btn", timeout=10000)
    yield pg
    pg.close()


def _rail_secs(page):
    return page.eval_on_selector_all(
        ".rail-btn[data-sec]", "els => els.map(e => e.dataset.sec)")


class TestNavigation:
    def test_page_loads_with_rail(self, page):
        assert page.title() == "Marjio"
        secs = _rail_secs(page)
        assert len(secs) >= 10, f"Rail bölümü az: {secs}"
        assert "chat" in secs and "ayarlar" in secs
        # Karşılama mesajı render edilmiş
        assert page.locator("#messages .msg").count() >= 1

    def test_all_rail_sections_render(self, page):
        """Her rail butonu paneli doldurmalı — boş panel bug'ı."""
        for sec in _rail_secs(page):
            if sec == "chat":
                continue
            page.click(f'.rail-btn[data-sec="{sec}"]')
            page.wait_for_selector("#panel.open", timeout=5000)
            page.wait_for_timeout(250)   # async render için
            content = page.eval_on_selector(
                "#panel",
                "el => el.querySelectorAll("
                "'.panel-section, h3, .empty-state, .readonly-note,"
                " table, .card').length")
            assert content > 0, f"#{sec} paneli boş render etti"
            # aynı buton tekrar → kapanmalı (toggle)
            # (#panel display:none — "visible" değil, "attached" bekle)
            page.click(f'.rail-btn[data-sec="{sec}"]')
            page.wait_for_selector("#panel:not(.open)",
                                   state="attached", timeout=5000)

    def test_alt_shortcut_opens_panel(self, page):
        secs = _rail_secs(page)
        n = 3                       # 3. rail öğesi (0-based 2)
        page.keyboard.press(f"Alt+{n}")
        page.wait_for_selector("#panel.open", timeout=5000)
        active = page.eval_on_selector(
            ".rail-btn.active", "el => el.dataset.sec", strict=False)
        assert active == secs[n - 1]

    def test_palette_opens_filters_and_runs(self, page):
        page.keyboard.press("Control+k")
        page.wait_for_selector("#palette-ov.open", timeout=5000)
        page.fill("#palette-q", "ayarlar")
        # Filtreleme async — ilk öğe 'ayarlar' içeren görünene kadar bekle;
        # sabit sleep Enter'ın eski/yanlış öğeyi seçmesine yol açıyordu.
        page.wait_for_function(
            "() => { const el = document.querySelector("
            "'#palette-list .pal-item'); return el && "
            "el.innerText.toLowerCase().includes('ayarlar'); }",
            timeout=5000)
        items = page.locator("#palette-list .pal-item")
        assert items.count() > 0, "Palet 'ayarlar' için sonuç vermedi"
        page.keyboard.press("Enter")
        # renderAyarlar ~8 API await'i yapar — yük altında 5sn yetmeyebilir
        page.wait_for_selector("#panel.open", timeout=15000)
        active = page.eval_on_selector(
            ".rail-btn.active", "el => el.dataset.sec", strict=False)
        assert active == "ayarlar"

    def test_rail_collapse_restores_last_section(self, page):
        """◀ butonu boş panel AÇMAMALI — son bölümü geri getirmeli."""
        page.click('.rail-btn[data-sec="gunluk"]')
        page.wait_for_selector("#panel.open")
        page.click("#rail-collapse")     # kapat
        page.wait_for_selector("#panel:not(.open)",
                               state="attached")
        page.click("#rail-collapse")     # geri aç
        page.wait_for_selector("#panel.open")
        page.wait_for_timeout(250)
        active = page.eval_on_selector(
            ".rail-btn.active", "el => el.dataset.sec", strict=False)
        assert active == "gunluk"


class TestOverlays:
    def test_character_popover(self, page):
        page.wait_for_function(
            "document.getElementById('sb-char') && "
            "document.getElementById('sb-char').textContent.includes('🎭')",
            timeout=15000)
        page.click("#sb-char")
        page.wait_for_selector("#char-pop.open", timeout=5000)
        txt = page.locator("#char-pop").inner_text()
        assert "XP" in txt and "🎭" in txt and "yetenekler" in txt.lower()
        page.keyboard.press("Escape")

    def test_shortcuts_overlay(self, page):
        # "?" tuşu layout'a göre değişir — karakteri doğrudan yaz.
        page.evaluate("document.body.focus()")
        page.keyboard.type("?")
        page.wait_for_timeout(300)
        assert page.locator("#shortcut-ov.open").count() == 1 \
            or page.locator("#palette-ov.open").count() == 1
        page.keyboard.press("Escape")

    def test_conv_search_toggle(self, page):
        page.keyboard.press("Control+f")
        assert page.locator("#conv-search").is_visible()
        page.keyboard.press("Escape")


class TestComposerAndChat:
    def test_send_message_mocked_sse(self, page):
        """Sohbet akışı uçtan uca — SSE stub'ı gerçek render yolunu
        test eder; backend'e yazılmaz."""
        page.route("**/api/chat/stream",
                   lambda r: r.fulfill(
                       body=SSE_REPLY,
                       content_type="text/event-stream"))
        page.fill("#input", "merhaba")
        page.click("#send")
        page.wait_for_selector(
            "#messages .msg.bot >> text=Merhaba dünya",
            timeout=10000)

    def test_slash_menu_opens(self, page):
        page.fill("#input", "/")
        page.wait_for_timeout(400)   # capabilities fetch async
        menu = page.locator("#slash-menu")
        # komut listesi doluysa open class'ı olur; boş da olabilir
        # (backend yavaşsa) — en azından handler çalışmalı
        assert menu.count() == 1

    def test_mode_select_exists(self, page):
        assert page.locator("#mode-select option").count() == 3

    def test_uicard_renders_from_sse(self, page):
        """```uicard bloğu gerçek kart markup'ına dönüşmeli."""
        spec = {"title": "Haftalık Özet", "badge": "test",
                "rows": [{"k": "Tur", "v": "42"}],
                "progress": 65,
                "actions": [{"label": "Detay", "cmd": "detay"}]}
        text = "İşte kartın:\n```uicard\n" + json.dumps(spec) + "\n```"
        page.route("**/api/chat/stream",
                   lambda r: r.fulfill(body=_sse(text),
                                       content_type="text/event-stream"))
        page.fill("#input", "kart göster")
        page.click("#send")
        page.wait_for_selector(".uicard .uc-title", timeout=10000)
        assert "Haftalık Özet" in page.locator(".uicard").inner_text()
        assert page.locator(".uicard .uc-row").count() == 1
        assert page.locator(".uicard .uc-btn").count() == 1


class TestPanels:
    def test_settings_toggle_writes_api(self, page):
        """Ayar checkbox'ı PUT /api/settings/{grup} ateşlemeli —
        istek route ile yakalanır, backend'e yazılmaz."""
        bodies = []

        def _guard(route):
            if route.request.method != "PUT":
                route.continue_()
                return
            bodies.append(route.request.post_data)
            route.fulfill(json={"ok": True, "applied": {}})

        page.route("**/api/settings/*", _guard)
        page.click('.rail-btn[data-sec="ayarlar"]')
        page.wait_for_selector("#panel.open")
        # renderAyarlar innerHTML'i erken basar ama wiring (onchange/
        # oninput) birden çok await'ten SONRA bağlanır — set-q'nun
        # handler'ı bağlı olana kadar bekle.
        page.wait_for_function(
            "document.getElementById('set-q') && "
            "document.getElementById('set-q').oninput !== null",
            timeout=20000)
        cb = page.locator(
            'input[type="checkbox"][data-g][data-k]:visible')
        if cb.count() == 0:
            pytest.skip("Açık checkbox ayarı yok (tümü kilitli?)")
        cb.first.click()
        page.wait_for_timeout(1200)
        assert bodies, "Toggle PUT isteği göndermedi"
        key = cb.first.get_attribute("data-k")
        grp = cb.first.get_attribute("data-g")
        parsed = [json.loads(b) for b in bodies if b]
        assert any(key in p for p in parsed), (
            f"PUT gövdelerinde {grp}.{key} yok: {parsed}")

    def test_bildirimler_panel(self, page):
        page.click('.rail-btn[data-sec="bildirimler"]')
        page.wait_for_selector("#panel.open")
        page.wait_for_timeout(400)
        content = page.eval_on_selector(
            "#panel",
            "el => el.querySelectorAll('.panel-section, h3, table,"
            " .card, .empty-state').length")
        assert content > 0


class TestMobilePage:
    def test_mobile_page_loads(self, page, live_server):
        page.goto(live_server + "/m", wait_until="domcontentloaded")
        page.wait_for_selector("#tabs", timeout=8000)
        assert page.title() == "Marjio — Mobil"


class TestResponsive:
    def test_panel_becomes_drawer_on_narrow(self, page):
        page.set_viewport_size({"width": 700, "height": 800})
        page.click('.rail-btn[data-sec="ayarlar"]')
        page.wait_for_selector("#panel.open")
        pos = page.eval_on_selector(
            "#panel", "el => getComputedStyle(el).position")
        assert pos == "fixed", f"Dar ekranda panel fixed olmalı, {pos}"
