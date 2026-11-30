"""Faz 3 yetenek-keşif telemetrisi — journal'dan "Yetenek önerisi"
kayıtlarını okuyup öneri isabet oranını ölçer.

Kullanım:  py -3.12 tools/eval_capability.py [--days N]

Kaynak: data/journal.jsonl — kind="system", summary="Yetenek önerisi"
Her kayıt: {suggested: [...], called: [...], hit: bool, hits: [...],
message: ...}

Rapor:
- isabet oranı (önerilen araçlardan ≥1'i çağrıldı mı)
- araç bazında precision (önerildiğinde çağrılma oranı)
- yanlış-pozitif örnekleri (öneri → araç çağrılmadı): eşik/alias
  ayarı bu listeye göre yapılır
- not: "hit=False" her zaman kötü değildir — model aracı başka
  yolla yapabilir ya da istek gerçekten araç gerektirmeyebilir;
  liste inceleme içindir.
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

_SUMMARY = "yetenek önerisi"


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


def main() -> None:
    days = 30
    if "--days" in sys.argv:
        days = int(sys.argv[sys.argv.index("--days") + 1])
    cutoff = time.time() - days * 86400
    recs = [e for e in _entries()
            if str(e.get("kind") or "").lower() == "system"
            and str(e.get("summary") or "").lower() == _SUMMARY
            and float(e.get("ts") or 0) >= cutoff]
    if not recs:
        print(f"son {days} günde 'Yetenek önerisi' kaydı yok "
              "(özellik yeni — tur verisi birikmeli)")
        return

    hits = sum(1 for e in recs if (e.get("data") or {}).get("hit"))
    print(f"{len(recs)} öneri kaydı (son {days} gün)")
    print(f"isabet oranı: {hits}/{len(recs)} "
          f"(%{100 * hits / len(recs):.0f})")

    # araç bazında precision: önerildiği turlarda çağrılma oranı
    sug_n: Counter = Counter()
    hit_n: Counter = Counter()
    false_pos: list[tuple[str, list, list]] = []
    for e in recs:
        d = e.get("data") or {}
        sug = d.get("suggested") or []
        called = set(d.get("called") or [])
        h = set(d.get("hits") or [])
        for n in sug:
            sug_n[n] += 1
            if n in h:
                hit_n[n] += 1
        if not d.get("hit"):
            false_pos.append((str(d.get("message") or "")[:70],
                              sug, sorted(called)[:6]))
    if sug_n:
        print("\naraç bazında precision (önerildiğinde çağrılma):")
        for name, n in sug_n.most_common(15):
            print(f"  {name:<22} {hit_n[name]}/{n} "
                  f"(%{100 * hit_n[name] / n:.0f})")

    if false_pos:
        print(f"\nyanlış-pozitif adayları ({len(false_pos)}) — "
              "inceleme listesi (hepsi hata değil):")
        for msg, sug, called in false_pos[:12]:
            print(f"  msg={msg!r}\n    öneri={sug} çağrılan={called}")

    # Öneri modu — eşikler sezgiyle değil bu rapora göre ayarlanır;
    # script ASLA ayar değiştirmez, yalnız önerir.
    rate = hits / len(recs)
    if rate < 0.5:
        print("\nÖNERİ: isabet <%50 — capabilitymatch gate "
              "eşiğini yükseltmeyi (4.0→4.5) ya da yanlış-pozitif "
              "listesine göre alias'ları gözden geçirmeyi düşün.")
    elif rate > 0.9 and len(recs) >= 10:
        print("\nÖNERİ: isabet >%90 — eşik muhtemelen gevşek; "
              "düşürmek daha fazla turu doğru araçla besleyebilir "
              "(yanlış-pozitif riski artar — dikkatli ol).")


if __name__ == "__main__":
    main()
