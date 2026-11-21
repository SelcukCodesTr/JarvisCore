"""JarvisCore yeniden başlatma yardımcısı.

/api/system/restart tarafından ayrı süreç olarak başlatılır:
1. Kısa bekleme (yanıt tarayıcıya ulaşsın)
2. Eski süreci kapat (masaüstü penceresi dahil — desktop.py'nin çocuğu)
3. `python -m jarviscore.desktop` ile temiz başlat

Kullanım: python tools/restart_app.py <eski_pid>
"""

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    old_pid = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    time.sleep(2.5)
    # Eski süreci kapat (gerekirse çocuklarıyla birlikte)
    if old_pid:
        subprocess.run(["taskkill", "/PID", str(old_pid), "/T", "/F"],
                       capture_output=True)
    time.sleep(1.0)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONIOENCODING"] = "utf-8"
    # Yeni masaüstü sürecini başlat (pencere geri açılır)
    subprocess.Popen(
        [sys.executable, "-m", "jarviscore.desktop"],
        cwd=str(ROOT), env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) |
        getattr(subprocess, "DETACHED_PROCESS", 0) |
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
