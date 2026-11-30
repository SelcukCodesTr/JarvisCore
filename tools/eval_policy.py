"""Politika/mod telemetrisi — journal'dan onay yükü ölçümü.
Kullanım:  py -3.12 tools/eval_policy.py [--days N]

Kaynak: data/journal.jsonl
- kind="policy_decision" → her kapı kararı (mod, tip, onay gerekli mi)
- kind="auto_approved"    → öğrenen otonominin otomatik geçişleri
  (via: pattern|session|project)

Rapor: mod bazında eylem dağılımı, ActionType bazında onay oranı,
otomatik-onay etkinliği ve onay yükü önerileri. Amaç: "SERBEST'e
geçmek onay yükümü azaltır mı?" sorusunu veriye dayalı cevaplamak.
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

    decisions, autos = [], []
    for e in ev:
        k = str(e.get("kind") or "")
        if k == "policy_decision":
            decisions.append(e)
        elif k == "auto_approved":
            autos.append(e)

    if not decisions and not autos:
        print(f"son {days} günde politika kaydı yok")
        return

    # Mod dağılımı
    mode_n = Counter()
    type_n = Counter()          # action type → toplam karar
    appr_n = Counter()          # action type → onay gerektiren
    deny_n = Counter()          # action type → reddedilen (finans vb.)
    risk_n = Counter()
    for e in decisions:
        d = (e.get("data") or {}).get("decision") or {}
        at = str((e.get("data") or {}).get("tool") or "?")
        mode = str(d.get("mode") or "?")
        mode_n[mode] += 1
        type_n[at] += 1
        if d.get("requires_approval"):
            appr_n[at] += 1
        if d.get("allowed") is False:
            deny_n[at] += 1
        risk_n[str(d.get("risk") or "?")] += 1

    print(f"son {days} gün: {len(decisions)} politika kararı, "
          f"{len(autos)} otomatik onay\n")

    print("MOD dağılımı:")
    for m, n in mode_n.most_common():
        print(f"  {m:10s} {n}")

    print("\nACTION_TYPE — onay yükü (onay gerektiren / toplam):")
    for at, n in type_n.most_common(15):
        a = appr_n[at]
        d = deny_n[at]
        flag = f"  ⛔{d} ret" if d else ""
        print(f"  {at:18s} {a:4d}/{n:<4d} onay%={100*a/n:4.0f}{flag}")

    if autos:
        via = Counter(str((e.get("data") or {}).get("via") or "?")
                      for e in autos)
        print(f"\nOTOMATİK ONAY ({len(autos)}): " +
              ", ".join(f"{k}={v}" for k, v in via.most_common()))
        if via.get("pattern", 0) == 0 and via.get("session", 0) == 0 \
                and via.get("project", 0) == 0:
            pass
    else:
        print("\nOTOMATİK ONAY: yok — öğrenen otonomi henüz "
              "devreye girmedi (SERBEST + ≥5 onay/0 red kalıbı "
              "gerekir; write_local ile sınırlı)")

    # Öneriler — rapor önerir, ayar değiştirmez
    heavy = [(at, appr_n[at], type_n[at])
             for at in type_n
             if type_n[at] >= 10 and appr_n[at] / type_n[at] > 0.8]
    if heavy:
        print("\nÖNERİ: sürekli onay bekleyen tipler var — "
              "Ayarlar→Güvenlik'te `require_approval_*` ile "
              "belirli tipi onaysız moda alabilirsin (riskli tipler "
              "için SERBEST de onay ister — tasarım gereği):")
        for at, a, n in sorted(heavy, key=lambda x: -x[1])[:6]:
            print(f"  {at}: {a}/{n} onay bekledi")
    if mode_n.get("serbest", 0) == 0 and len(decisions) >= 20:
        print("\nÖNERİ: hiç SERBEST karar yok — öğrenen otonomi "
              "ölçülemiyor. write_local ağırlıklı kullanımda "
              "SERBEST denemesi onay yükünü azaltabilir "
              "(diğer tipler yine onaylı kalır).")


if __name__ == "__main__":
    main()
