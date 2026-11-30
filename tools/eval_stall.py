"""stall_detect + DoD yığınını journal verisiyle offline değerlendirme.

Kullanım:  py -3.12 tools/eval_stall.py [--last N] [--kind chat]

Journal'daki son kullanıcı/asan mesaj çiftlerini alır, her birini
stall_detect ile sınıflandırır ve dağılım + düşük-marjinli (belirsiz)
vakaları listeler. Eşik ayarı (_MIN_SCORE/_MIN_MARGIN) ve prototip
genişletmesi bu rapora göre yapılır — sezgi değil veri.

Not: semantik katman canlı bge-m3 embedder ister (port 8086); embedder
kapalıysa yalnız regex katmanı raporlanır.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(errors="replace")  # cp1254 konsolunda emoji güvenli

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

JOURNAL = Path(__file__).resolve().parents[1] / "data" / "conversations.json"


def _entries(limit: int) -> list[dict]:
    """conversations.json → düz mesaj listesi (eskiden yeniye)."""
    if not JOURNAL.exists():
        return []
    try:
        convs = json.loads(JOURNAL.read_text(encoding="utf-8"))
    except Exception:
        return []
    msgs: list[dict] = []
    for c in convs:
        for m in c.get("messages") or []:
            role = str(m.get("role") or "")
            content = str(m.get("content") or "")
            if role in ("user", "assistant") and content.strip():
                msgs.append({"role": role, "content": content.strip()})
    return msgs[-limit * 2:]


def _pairs(entries: list[dict], limit: int) -> list[tuple[str, str]]:
    """(kullanıcı, asistan) mesaj çiftleri çıkar."""
    pairs = []
    pending_user = None
    for e in entries:
        role = e.get("role")
        msg = e.get("content") or ""
        if role == "user":
            pending_user = msg
        elif role == "assistant" and pending_user:
            pairs.append((pending_user, msg))
            pending_user = None
    return pairs[-limit:]


def main() -> None:
    last = 200
    if "--last" in sys.argv:
        last = int(sys.argv[sys.argv.index("--last") + 1])
    from marjio.core import stall_detect as sd

    pairs = _pairs(_entries(last * 4), last)
    if not pairs:
        print("journal'da çift bulunamadı")
        return
    req_dist = Counter()
    rep_dist = Counter()
    uncertain = []
    all_margins = []
    confident_n = 0
    embed_ok = sd._embedder_ready()
    print(f"embedder: {'HAZIR' if embed_ok else 'KAPALI (regex-only)'}")
    print(f"{len(pairs)} çift taranıyor...\n")
    for user, reply in pairs:
        req = sd.classify(user, "request")
        rep = sd.classify(reply[-1500:], "reply")
        for cls in (req, rep):
            if cls and cls[1] >= sd._MIN_SCORE \
                    and cls[2] >= sd._MIN_MARGIN:
                confident_n += 1
        req_dist[req[0] if req else "?"] += 1
        rep_dist[rep[0] if rep else "?"] += 1
        # düşük margin = karar sınırda — prototip/eşik gözden geçir
        for cls, tag in ((req, "req"), (rep, "rep")):
            if cls:
                all_margins.append(cls[2])
                if cls[2] < 0.05:
                    uncertain.append((tag, cls[2],
                                      (user if tag == "req"
                                       else reply)[:80]))
    print("İSTEK dağılımı:", dict(req_dist))
    print("YANIT dağılımı:", dict(rep_dist))
    margins = sorted(all_margins)
    print(f"güvenli sınıflandırma (skor>={sd._MIN_SCORE}, "
          f"margin>={sd._MIN_MARGIN}): {confident_n} / "
          f"{len(pairs) * 2}")
    print(f"\nbelirsiz (margin<0.05): {len(uncertain)} / "
          f"{len(pairs) * 2} sınıflandırma")
    if margins:
        print(f"margin dağılımı: min={margins[0]:.3f} "
              f"medyan={margins[len(margins)//2]:.3f} "
              f"max={margins[-1]:.3f}")
    for kind, margin, text in uncertain[:15]:
        print(f"  [{kind} m={margin:.3f}] {text!r}")
    # Öneri modu — rapor önerir, ayar değiştirmez
    if margins and margins[len(margins) // 2] < 0.05:
        print("\nÖNERİ: margin medyanı <0.05 — önce prototipleri "
              "genişletmeyi dene; _MIN_MARGIN düşürmek güvenli "
              "sınıflandırmayı artırır ama yanlış-nudge riski doğurur.")


if __name__ == "__main__":
    main()
