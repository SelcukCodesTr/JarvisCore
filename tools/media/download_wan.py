"""Wan2.2 indirme — aria2c çok-bağlantılı resume destekli.

Her dosya aria2c ile -x16 -s16 indirilir; CDN'in tek-bağlantı
kısıtlamasını aşmak için parçalı indirme kullanır.
"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.request
from pathlib import Path

REPO = "Wan-AI/Wan2.2-TI2V-5B-Diffusers"
DEST = Path(r"E:\JarvisCoreModels\video\Wan2.2-TI2V-5B-Diffusers")
ARIA2 = (r"C:\Users\kullanici\AppData\Local\Microsoft\WinGet\Packages"
         r"\aria2.aria2_Microsoft.Winget.Source_8wekyb3d8bbwe"
         r"\aria2-1.37.0-win-64bit-build1\aria2c.exe")
SKIP_PREFIXES = ("assets/", "examples/")
MIN_SIZE = 1_000_000  # küçük dosyalar curl ile de olur ama aria2 da halleder


def list_files() -> list[tuple[str, int]]:
    with urllib.request.urlopen(
            f"https://huggingface.co/api/models/{REPO}?blobs=true",
            timeout=30) as r:
        data = json.loads(r.read().decode())
    return [(s["rfilename"], s.get("size") or 0)
            for s in data["siblings"]
            if not s["rfilename"].startswith(SKIP_PREFIXES)]


def download(rel: str, size: int) -> str:
    out = DEST / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    # Zaten tam inmişse atla
    if out.exists() and size and out.stat().st_size >= size:
        return f"VAR {rel}"
    url = f"https://huggingface.co/{REPO}/resolve/main/{rel}"
    cmd = [ARIA2, "-x", "16", "-s", "16", "-k", "4M", "-c",
           "--max-tries=0", "--retry-wait=5", "--connect-timeout=30",
           "--timeout=120", "--summary-interval=0", "--console-log-level=warn",
           "--allow-overwrite=true", "-d", str(out.parent),
           "-o", out.name, url]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=None)
    if p.returncode == 0 and out.exists():
        return f"OK {rel} ({out.stat().st_size/1e9:.2f} GB)"
    return f"FAIL {rel} rc={p.returncode} {(p.stderr or '')[-200:]}"


def main() -> int:
    files = sorted(list_files(), key=lambda t: -t[1])  # büyükler önce
    print(f"{len(files)} dosya -> {DEST}", flush=True)
    fails = []
    for rel, size in files:
        msg = download(rel, size)
        print(msg, flush=True)
        if msg.startswith("FAIL"):
            fails.append(msg)
    total = sum(f.stat().st_size for f in DEST.rglob("*") if f.is_file())
    print(f"BITTI - toplam {total/1e9:.1f} GB, hatali: {len(fails)}",
          flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
