"""Faz 5 tarayıcı telemetrisi — journal'dan browser_act/observe
ölçümleri. eval_fallback'in tarayıcı karşılığı: selector/eylem
eşikleri sezgiyle değil veriyle ayarlanır.

Kullanım:  py -3.12 tools/eval_browser.py [--days N]

Kaynak: data/journal.jsonl — kind="tool" kayıtları
- "Tarayıcı eylemi: <action> <url>" → action bazında ok/hata,
  elapsed_ms, navigated, hata nedeni histogramı
- "Tarayıcı gözlemi: <url>"       → observe frekansı
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.stdout.reconfigure(errors="replace")

JOURNAL = (Path(__file__).resolve().parents[1]
           / "data" / "journal.jsonl")

_ACT_PREFIX = "tarayıcı eylemi"
_OBS_PREFIX = "tarayıcı gözlemi"


def _entries() -> list[dict]:
    if not JOURNAL.exists():
        return []
    out = []
    for line in JOURNAL.read_text(
            encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def _err_kind(err: str) -> str:
    e = (err or "").lower()
    if "bulunamadı" in e:
        return "element-bulunamadi"
    if "timeout" in e or "timed out" in e:
        return "timeout"
    return (e[:48] or "?")


def main() -> None:
    days = 30
    if "--days" in sys.argv:
        days = int(sys.argv[sys.argv.index("--days") + 1])
    cutoff = time.time() - days * 86400
    ev = [e for e in _entries()
          if e.get("kind") == "tool"
          and float(e.get("ts") or 0) >= cutoff]

    acts, obss = [], []
    for e in ev:
        s = str(e.get("summary") or "").lower()
        if s.startswith(_ACT_PREFIX):
            acts.append(e)
        elif s.startswith(_OBS_PREFIX):
            obss.append(e)

    print(f"son {days} gün: {len(acts)} browser_act, "
          f"{len(obss)} browser_observe kaydı\n")
    if not acts:
        print("browser_act kaydı yok — özellik yeni veya hiç "
              "kullanılmadı")
        return

    per_action = defaultdict(lambda: Counter())
    errs = Counter()
    nav_n = 0
    site_n = 0
    elapsed = []
    site_pairs = Counter()
    for e in acts:
        d = e.get("data") or {}
        a = str(d.get("action") or "?")
        ok = bool(d.get("ok"))
        per_action[a]["ok" if ok else "fail"] += 1
        if d.get("navigated"):
            nav_n += 1
        if d.get("site_changed"):
            site_n += 1
            site_pairs[f"{str(d.get('url') or '')[:60]} → "
                       f"{str(d.get('final_url') or '')[:60]}"] += 1
        if d.get("elapsed_ms"):
            elapsed.append(int(d["elapsed_ms"]))
        if not ok:
            errs[_err_kind(str(d.get("error") or ""))] += 1

    print("ACTION dağılımı:")
    for a, c in sorted(per_action.items()):
        n = c["ok"] + c["fail"]
        print(f"  {a:8s} {c['ok']:3d} ok / {c['fail']:3d} hata "
              f"(%{100*c['ok']/n:.0f} başarı)")
    total_ok = sum(c["ok"] for c in per_action.values())
    total_n = sum(sum(c.values()) for c in per_action.values())
    print(f"\nTOPLAM: {total_ok}/{total_n} başarılı "
          f"(%{100*total_ok/total_n:.0f})")
    print(f"yönlendirilen eylem: {nav_n}")
    # Çapraz-site navigasyon — "serbest gezinme" sınırını kodla
    # zorlamanın maliyet/fayda analizi bu orana göre yapılır:
    # düşükse aynı-site kuralı güvenli, yüksekse (login/arama
    # ağırlıklı) kural sisteme zarar verir.
    if total_n:
        pct = 100 * site_n / total_n
        print(f"çapraz-site navigasyon: {site_n}/{total_n} (%{pct:.0f})")
        if site_pairs:
            print("  site çiftleri:")
            for pair, n in site_pairs.most_common(5):
                print(f"    {n:3d}  {pair}")
        if site_n >= 3:
            if pct < 5:
                print("\n  ÖNERİ: çapraz-site <%5 — aynı-site (eTLD+1)"
                      " navigasyon kuralı kodla zorlanabilir; login/"
                      "SSO akışları büyük ihtimalle korunur.")
            elif pct > 20:
                print("\n  ÖNERİ: çapraz-site >%20 — aynı-site kuralı "
                      "meşru akışları (arama→sonuç, OAuth, SSO) kırar; "
                      "onay kapısı + route policy yeterli görünüyor, "
                      "kural KOYMA.")
            else:
                print("\n  ÖNERİ: çapraz-site %5-20 bandı — karar "
                      "için site çiftlerini incele; bilinçli akışlar "
                      "(login/arama) mı yoksa savrulma mı?")
    if elapsed:
        elapsed.sort()
        print(f"elapsed_ms: medyan={elapsed[len(elapsed)//2]} "
              f"max={elapsed[-1]}")
    if errs:
        print("\nHATA nedenleri:")
        for k, n in errs.most_common(10):
            print(f"  {n:3d}  {k}")
        if errs.get("element-bulunamadi", 0) >= 2:
            print("\n  💡 İpucu: element-bulunamadi yoğunsa selector "
                  "kalitesi düşük — observe çıktısındaki metinle "
                  "text= eşleşmesi daha dayanıklı olabilir.")


if __name__ == "__main__":
    main()
