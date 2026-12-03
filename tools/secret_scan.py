"""CI secret taraması — commit'lenen dosyalarda yüksek güvenilirlikli
sır kalıpları arar. `core/redact.py`'nin maskelediği desenlerin
sıkı alt kümesi kullanılır (generic `key=value` desenleri kod ve
testlerde çok yanlış pozitif ürettiği için dahil edilmez).

Kullanım: `python tools/secret_scan.py` — bulgu varsa exit 1.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Yalnızca neredeyse kesin sır olan kalıplar
PATTERNS: list[tuple[str, re.Pattern]] = [
    ("openai/sk token", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("github pat", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}")),
    ("github fine-grained", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("aws access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("private key bloğu", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("url user:pass", re.compile(
        r"https?://[^:\s/]+:[^@\s/]{3,}@")),
    ("jwt", re.compile(
        r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
]

SKIP_DIRS = {".git", "node_modules", "data", "__pycache__",
             ".venv", "venv", "runtime", ".pytest_cache",
             "dist", "build"}
SKIP_FILES = {"tools/secret_scan.py", "src/marjio/core/redact.py",
              "tests/test_redact.py", "tests/test_argguard.py"}
BINARY_EXT = {".gguf", ".bin", ".exe", ".dll", ".zip", ".png",
              ".jpg", ".jpeg", ".mp4", ".wav", ".pt", ".onnx",
              ".pkl", ".pyc", ".ico", ".icns"}
MAX_BYTES = 2_000_000


def tracked_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files"], cwd=ROOT, capture_output=True,
            text=True, timeout=30)
        files = [ROOT / f for f in out.stdout.splitlines() if f.strip()]
        if files:
            return files
    except Exception:  # noqa: BLE001 — git yoksa yedek tarama
        pass
    files = []
    for p in ROOT.rglob("*"):
        if p.is_file() and not SKIP_DIRS & set(p.parts):
            files.append(p)
    return files


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    hits: list[str] = []
    n_files = 0
    for f in tracked_files():
        rel = f.relative_to(ROOT).as_posix()
        if rel in SKIP_FILES or f.suffix.lower() in BINARY_EXT:
            continue
        try:
            if f.stat().st_size > MAX_BYTES:
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        n_files += 1
        for i, line in enumerate(text.splitlines(), 1):
            for name, rx in PATTERNS:
                if rx.search(line):
                    hits.append(f"{rel}:{i} [{name}]")
                    break
    if hits:
        print("❌ Secret taraması: şüpheli kalıplar bulundu:")
        for h in hits[:50]:
            print("  " + h)
        if len(hits) > 50:
            print(f"  … +{len(hits) - 50} satır")
        print("\nBu dosyalar gerçek sır içeriyorsa geçmişten temizleyin "
              "(git filter-repo / BFG) ve anahtarı ROTATE edin.")
        return 1
    print(f"✅ Secret taraması temiz ({n_files} dosya)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
