"""Birleşik otonomi raporu — tüm eval script'lerini tek komutta
koşturur. Faz 1/3/4/5 telemetri döngülerinin ortak görünümü.

Kullanım:  py -3.12 tools/eval_all.py [--skip-stall] [--skip-cap]

Alt script'ler:
  eval_stall.py      → istek/yanıt sınıflandırma margin'leri (Faz 1)
  eval_fallback.py   → eskalasyon/probe/DoD korelasyonu (Faz 4)
  eval_capability.py → yetenek önerisi isabeti (Faz 3)
  eval_browser.py    → browser_act başarı/hata telemetrisi (Faz 5)
  eval_policy.py     → onay yükü / mod dağılımı / oto-onay (politika)
  eval_quality.py    → golden-set çıktı kalitesi (canlı model; --quality)

eval_stall yavaş olabilir (canlı bge-m3 embedder çağrıları) —
--skip-stall ile atlanabilir.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(errors="replace")

TOOLS = Path(__file__).resolve().parent


def _run(script: str, extra: list[str] | None = None) -> None:
    print("\n" + "=" * 70)
    print(f"  {script}")
    print("=" * 70)
    cmd = [sys.executable, str(TOOLS / script), *(extra or [])]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    print(r.stdout)
    if r.returncode != 0:
        print(f"!! {script} çıkış kodu {r.returncode}")
        if r.stderr:
            print(r.stderr[-1500:])


def main() -> None:
    # --skip-stall --skip-cap gibi çoklu bayrak
    skip = {a.split("--skip-", 1)[1] for a in sys.argv
            if a.startswith("--skip-")}

    if "stall" not in skip:
        _run("eval_stall.py")
    else:
        print("\n(eval_stall atlandı — --skip-stall)")
    if "fallback" not in skip:
        _run("eval_fallback.py")
    if "cap" not in skip and "capability" not in skip:
        _run("eval_capability.py")
    if "browser" not in skip:
        _run("eval_browser.py")
    if "policy" not in skip:
        _run("eval_policy.py")
    # eval_quality canlı model çağrısı yapar (yavaş) — varsayılan
    # kapalı; --quality ile açılır.
    if "--quality" in sys.argv:
        _run("eval_quality.py")
    else:
        print("\n(eval_quality atlandı — canlı model gerekir; "
              "--quality ile açılır)")


if __name__ == "__main__":
    main()
