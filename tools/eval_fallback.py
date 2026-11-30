"""Faz 4 fallback telemetrisi — journal'dan eskalasyon/protokol/DoD
ölçümleri. stall_detect.eval'in fallback karşılığı: eşikler sezgiyle
değil veriyle ayarlanır.

Kullanım:  py -3.12 tools/eval_fallback.py [--days N]

Kaynak: data/journal.jsonl
- "Oto-eskalasyon: A → B"        → eskalasyon sıklığı/çifti
- "Native-tools probu"           → probe sonuçları (model başına)
- "Native tools desteklenmiyor"  → lazy fallback düşüşleri
- "DoD denetimi"                 → jüri/nudge kararları; eskalasyon
                                   penceresiyle korele edilir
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

_ESC_RE = "oto-eskalasyon"
_PROBE = "native-tools probu"
_DROP = "native tools desteklenmiyor"
_DOD = "dod denetimi"

# Eskalasyondan sonraki bu pencere içindeki DoD kaydı aynı tura
# ait sayılır (jüri tur sonunda tek sefer ateşlenir).
_DOD_WINDOW_S = 900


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
    ev = [e for e in _entries()
          if float(e.get("ts") or 0) >= cutoff]
    if not ev:
        print("journal'da kayıt yok")
        return

    esc, probes, drops, dods = [], [], [], []
    for e in ev:
        s = str(e.get("summary") or "").lower()
        if _ESC_RE in s:
            esc.append(e)
        elif _PROBE in s:
            probes.append(e)
        elif _DROP in s:
            drops.append(e)
        elif _DOD in s:
            dods.append(e)

    print(f"son {days} gün: {len(ev)} journal kaydı\n")

    # --- Eskalasyonlar ---
    pairs = Counter()
    per_day = Counter()
    for e in esc:
        s = str(e.get("summary") or "")
        # "Oto-eskalasyon: A → B"
        pair = s.split(":", 1)[-1].strip() if ":" in s else s
        pairs[pair] += 1
        per_day[time.strftime("%Y-%m-%d",
                              time.localtime(e["ts"]))] += 1
    print(f"OTO-ESKALASYON: {len(esc)} olay")
    for p, n in pairs.most_common(8):
        print(f"  {n:4d}  {p}")
    if per_day:
        print("  gün başına:",
              " ".join(f"{d}:{n}" for d, n in
                       sorted(per_day.items())[-10:]))

    # --- Native-tools probu / düşüşleri ---
    probe_res = defaultdict(lambda: Counter())
    for e in probes:
        d = e.get("data") or {}
        probe_res[str(d.get("model") or "?")][
            "ok" if d.get("ok") else "fail"] += 1
    drop_models = Counter(
        str((e.get("data") or {}).get("model")
            or e.get("summary") or "?")[:60]
        for e in drops)
    print(f"\nNATIVE-TOOLS PROBU: {len(probes)} sonuç")
    for m, c in sorted(probe_res.items()):
        print(f"  {m}: ok={c['ok']} fail={c['fail']}")
    print(f"LAZY DÜŞÜŞ (probe'suz yakalanan): {len(drops)}")
    for m, n in drop_models.most_common(8):
        print(f"  {n:3d}  {m}")

    # --- DoD kararları: eskalasyon penceresi korelasyonu ---
    esc_ts = sorted(float(e["ts"]) for e in esc)

    def _near_esc(ts: float) -> bool:
        # en yakın eskalasyon bu turdan önce _DOD_WINDOW_S içinde mi
        import bisect
        i = bisect.bisect_right(esc_ts, ts) - 1
        return i >= 0 and ts - esc_ts[i] <= _DOD_WINDOW_S

    tot = Counter()
    near = Counter()
    for e in dods:
        d = e.get("data") or {}
        fired = bool(d.get("judge_fired") or d.get("items_nudge")
                     or d.get("count_nudge") or d.get("ack_nudge"))
        missing = bool(d.get("judge_missing"))
        tot["n"] += 1
        tot["fired" if fired else "clean"] += 1
        tot["missing" if missing else "nomiss"] += 1
        if _near_esc(float(e["ts"])):
            near["n"] += 1
            near["fired" if fired else "clean"] += 1
            near["missing" if missing else "nomiss"] += 1
    print(f"\nDoD DENETİMİ: {tot['n']} kayıt "
          f"(eskalasyon penceresinde: {near['n']})")
    if tot["n"]:
        print(f"  tüm turlar : müdahale={tot['fired']} "
              f"temiz={tot['clean']} | jüri-eksik={tot['missing']}")
    if near["n"]:
        print(f"  fallback'te: müdahale={near['fired']} "
              f"temiz={near['clean']} | jüri-eksik={near['missing']}")
        if tot["n"] > near["n"]:
            nf = tot["fired"] - near["fired"]
            nn = tot["n"] - near["n"]
            print(f"  birincil modelde (kalan): müdahale={nf} "
                  f"temiz={nn - nf}")

    # Yorum
    print("\nYORUM:")
    if not esc:
        print("  eskalasyon yok — fallback yolu henüz tetiklenmedi")
    if drops and not probes:
        print("  ⚠ probe cache boş ama lazy düşüş var — "
              "eski sürümden kalan kayıtlar olabilir")
    if probes and all(c["ok"] == 0 and c["fail"] == 0
                      for c in probe_res.values()):
        pass


if __name__ == "__main__":
    main()
