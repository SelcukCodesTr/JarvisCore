"""UI test piramidi — Katman 3 (görsel regresyon) + Katman 4
(erişilebilirlik ratchet).

Katman 3: kararlı UI bölgelerinin screenshot baseline'ları
(`baselines/*.png`) ile pixel-diff karşılaştırması. Dinamik veri
içeren paneller (durum, journal, eser listesi) kapsam dışı — yalnızca
statik krom: rail, composer, kısayol kartı. Baseline'lar bu makinenin
font/render çıktısına özgüdür — başka makinede/CI'da ilk koşuda
baseline yoksa otomatik oluşur (skip), font farkı yüzünden sürekli
kırmızıya düşerse `baselines/*.png` silinip yeniden koşulur
(kasıtlı UI değişikliğinde de aynı yol).

Katman 4: axe-core ihlal taraması. İlk koşuda bulunan ihlaller
`a11y_baseline.json`'a "bilinen borç" olarak işlenir; test yalnızca
YENİ critical/serious ihlalde düşer (ratchet — borç büyümez,
küçülmesi serbest). axe.min.js `vendor/` altında vendored — ağ
gerektirmez.

Çalıştırma: `python -m pytest tests/e2e/test_visual_a11y.py -q`
"""
import json
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright  # noqa: E402

PIL = pytest.importorskip("PIL")

ROOT = Path(__file__).resolve().parents[2]
E2E = Path(__file__).resolve().parent
BASELINES = E2E / "baselines"
AXE = E2E / "vendor" / "axe.min.js"
A11Y_BASELINE = E2E / "a11y_baseline.json"

# Görsel baseline hedefleri — yalnızca statik krom (canlı veri yok)
SHOT_TARGETS = [
    ("rail", "#rail"),
    ("composer", "#composer"),
    ("shortcut-card", "#shortcut-card"),
]

_MAX_DIFF_RATIO = 0.02          # %2 pixel toleransı (AA/font dalgalanması)


# --- fixture'lar: test_ui_e2e ile aynı sunucu/browser deseni ----------

import os  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

PORT = 18766                      # e2e suite'iyle çakışmasın
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture(scope="session")
def live_server(tmp_path_factory):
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
                         name="e2e-visual-uvicorn")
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
    try:
        if pg.locator("#landing.show").count():
            pg.locator("#land-go").click()
    except Exception:
        pass
    pg.wait_for_selector("#rail .rail-btn", timeout=10000)
    yield pg
    pg.close()


class TestVisualRegression:
    """Katman 3 — screenshot baseline + pixel diff."""

    def _open_shortcut_card(self, page):
        page.evaluate("document.body.focus()")
        page.keyboard.type("?")
        page.wait_for_selector("#shortcut-ov.open", timeout=5000)
        page.wait_for_timeout(200)      # geçiş animasyonu otursun

    @pytest.mark.parametrize("name,selector", SHOT_TARGETS)
    def test_baseline(self, page, name, selector, tmp_path):
        if name == "shortcut-card":
            self._open_shortcut_card(page)
            locator = page.locator("#shortcut-card")
        else:
            locator = page.locator(selector)
        locator.wait_for(state="visible", timeout=5000)
        page.wait_for_timeout(300)      # font/layout otursun
        shot = tmp_path / f"{name}-actual.png"
        locator.screenshot(path=str(shot), animations="disabled")
        base = BASELINES / f"{name}.png"
        if not base.exists():
            BASELINES.mkdir(parents=True, exist_ok=True)
            base.write_bytes(shot.read_bytes())
            pytest.skip(f"baseline oluşturuldu: {name}")
        from PIL import Image, ImageChops  # noqa: PLC0415
        a = Image.open(base).convert("RGB")
        b = Image.open(shot).convert("RGB")
        if a.size != b.size:
            pytest.fail(f"{name}: boyut değişti {a.size} → {b.size}")
        diff = ImageChops.difference(a, b).convert("L")
        # >24 parlaklık farkı = anlamlı piksel değişimi sayılır
        mask = diff.point(lambda p: 255 if p > 24 else 0)
        hist = mask.histogram()
        changed = sum(hist[1:])
        ratio = changed / (a.size[0] * a.size[1])
        assert ratio <= _MAX_DIFF_RATIO, (
            f"{name}: %{ratio*100:.2f} piksel değişti "
            f"(tolerans %{_MAX_DIFF_RATIO*100:.0f}) — "
            f"kasıtlı değişimse baseline'ı yenile")


class TestAccessibility:
    """Katman 4 — axe-core ratchet."""

    _RUN_JS = """
    async () => {
      const r = await axe.run(document, {
        resultTypes: ['violations']
      });
      return r.violations.map(v => ({
        id: v.id, impact: v.impact, help: v.help,
        nodes: v.nodes.slice(0, 3).map(n => n.target.join(' '))
      }));
    }"""

    def _known(self) -> set[str]:
        if not A11Y_BASELINE.exists():
            return set()
        try:
            data = json.loads(A11Y_BASELINE.read_text("utf-8"))
            return {f"{v['id']}|{v['impact']}|{n}"
                    for v in data.get("violations", [])
                    for n in v.get("nodes", [])}
        except Exception:
            return set()

    def test_axe_no_new_violations(self, page):
        if not AXE.exists():
            pytest.skip("axe.min.js vendored değil")
        page.add_script_tag(path=str(AXE))
        violations = page.evaluate(self._RUN_JS)
        # critical/serious ihlaller ratchet'e tabi; minor/moderate
        # bilgi amaçlı raporlanır (testi düşürmez).
        serious = [v for v in violations
                   if v.get("impact") in ("critical", "serious")]
        known = self._known()
        new = []
        for v in serious:
            for n in v.get("nodes", []):
                key = f"{v['id']}|{v['impact']}|{n}"
                if key not in known:
                    new.append({"rule": v["id"], "impact": v["impact"],
                                "help": v["help"], "target": n})
        if new:
            pytest.fail(
                "Yeni erişilebilirlik ihlalleri:\n"
                + json.dumps(new, ensure_ascii=False, indent=1))
