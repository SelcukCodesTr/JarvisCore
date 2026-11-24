"""UI olcum harness'i (roadmap M0).

Calisan JarvisCore sunucusuna baglanir, her paneli acar, yatay tasma
olup olmadigini olcer ve ekran goruntusu kaydeder.

Kullanim:
    python tools/ui_shot.py                 # tum bolumler
    python tools/ui_shot.py medya ayarlar   # secili bolumler
    python tools/ui_shot.py --base http://127.0.0.1:8765

Assert kriteri (roadmap):
    - document.documentElement.scrollWidth == window.innerWidth
    - #panel ve cocuklarinin sag kenari viewport icinde
    - panel icindeki gorunur metin bloklari 0 genislige cokmemis
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

SECTIONS = [
    "sohbetler", "durum", "modeller", "medya", "projeler",
    "ayarlar", "gunluk", "yetenekler", "profil", "bildirimler", "botlar",
]

# panel genisligi altinda kalan, tek karakter genisligine cokmus
# elemanlari yakalamak icin esik (px)
MIN_USABLE_W = 12


def measure(page) -> dict:
    return page.evaluate(
        """() => {
        const de = document.documentElement;
        const panel = document.querySelector('#panel');
        const bad = [];
        const panelRect = panel ? panel.getBoundingClientRect() : null;
        if (panel) {
          for (const el of panel.querySelectorAll('*')) {
            const r = el.getBoundingClientRect();
            if (!r.width || !r.height) continue;
            const cs = getComputedStyle(el);
            if (cs.visibility === 'hidden' || cs.display === 'none') continue;
            const text = (el.textContent || '').trim();
            // tek karakterlik işaretler (■/→/·) doğal olarak dardır — sayma
            if (text && r.width < 12 && el.children.length === 0 &&
                /[A-Za-zÇĞİÖŞÜçğıöşü0-9]{2,}/.test(text))
              bad.push({kind: 'squeezed', tag: el.tagName.toLowerCase(),
                        cls: el.className, w: Math.round(r.width),
                        text: text.slice(0, 40)});
            if (panelRect && r.right > panelRect.right + 1)
              bad.push({kind: 'panel-overflow', tag: el.tagName.toLowerCase(),
                        cls: el.className, right: Math.round(r.right),
                        panelRight: Math.round(panelRect.right),
                        text: text.slice(0, 40)});
          }
        }
        // Kasitli olarak ekran disinda tutulan (kapali cekmece/panel)
        // kokler — tasma sayilmaz.
        const offscreenRoots = '#sources-panel:not(.open), ' +
          '#cockpit:not(.open), #media-lb:not(.open), #landing:not(.show), ' +
          '#browser-panel:not(.open), #palette-ov:not(.open), ' +
          '#confirm-ov:not(.open), #cap-modal-ov:not(.open), ' +
          '#preview-ov:not(.open), #fp-ov:not(.open)';
        const over = [...document.querySelectorAll('body *')]
          .filter(el => {
            if (el.closest(offscreenRoots)) return false;
            const r = el.getBoundingClientRect();
            const cs = getComputedStyle(el);
            if (cs.position === 'fixed' || cs.visibility === 'hidden') return false;
            return r.width > 0 && r.right > window.innerWidth + 1;
          }).slice(0, 8)
          .map(el => ({tag: el.tagName.toLowerCase(), cls: el.className,
                       right: Math.round(el.getBoundingClientRect().right)}));
        return {
          docW: de.scrollWidth, winW: window.innerWidth,
          bodyW: document.body.scrollWidth,
          panelW: panelRect ? Math.round(panelRect.width) : 0,
          panelScrollW: panel ? panel.scrollWidth : 0,
          overflow: over, bad: bad.slice(0, 25),
        };
      }"""
    )


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("sections", nargs="*", default=None)
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--out", default="docs/ui_shots")
    ap.add_argument("--width", type=int, default=1366)
    ap.add_argument("--height", type=int, default=860)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    sections = args.sections or SECTIONS
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report: dict[str, dict] = {}
    failures: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(
            viewport={"width": args.width, "height": args.height},
            locale="tr-TR",
        )
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(args.base + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        # landing / ilk calistirma overlay'i olcumu bozmasin
        page.evaluate("""() => {
            document.querySelector('#landing')?.classList.remove('show');
        }""")
        for sec in sections:
            page.evaluate("s => openSection(s)", sec)
            try:
                page.wait_for_function(
                    "() => { const t = document.querySelector('#panel')?.innerText || '';"
                    " return t && !t.includes('Yükleniyor'); }",
                    timeout=10000)
            except Exception:
                pass
            page.wait_for_timeout(700)
            page.evaluate("() => { const p = document.querySelector('#panel');"
                          " if (p) p.scrollTop = 0; }")
            page.wait_for_timeout(400)
            m = measure(page)
            report[sec] = m
            shot = out / f"{sec}.png"
            page.screenshot(path=str(shot))
            ok = m["docW"] <= m["winW"] and not m["overflow"] and not m["bad"]
            if not ok:
                failures.append(sec)
            print(f"[{'OK ' if ok else 'FAIL'}] {sec:12s} "
                  f"docW={m['docW']} winW={m['winW']} panel={m['panelW']} "
                  f"panelScroll={m['panelScrollW']} "
                  f"overflow={len(m['overflow'])} bad={len(m['bad'])}")
            for b in m["bad"][:5]:
                print(f"        - {b['kind']}: <{b['tag']} class=\"{b['cls']}\"> "
                      f"{b.get('text', '')}")
            page.evaluate("() => closePanel()")
            page.wait_for_timeout(150)
        if errors:
            print("JS hatalari:", file=sys.stderr)
            for e in errors[:10]:
                print("  " + e, file=sys.stderr)
        browser.close()

    if args.json:
        Path(args.json).write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    if failures:
        print(f"\nBASARISIZ: {', '.join(failures)}", file=sys.stderr)
        return 1
    print("\nTum paneller temiz.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
