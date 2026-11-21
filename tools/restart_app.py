"""JarvisCore yeniden başlatma yardımcısı.

/api/system/restart tarafından ayrı süreç olarak başlatılır:
1. Kısa bekleme (yanıt tarayıcıya ulaşsın)
2. Eski süreci kapat (masaüstü penceresi dahil — desktop.py'nin çocuğu)
3. Yüzeye göre yeniden başlat:
   - JARVIS_SURFACE=desktop (pywebview ile açıldı) → `python -m jarviscore.desktop`
   - aksi halde (baslat.bat / doğrudan uvicorn) → yalnızca sunucu,
     pencere AÇILMAZ.

Kullanım: python tools/restart_app.py <eski_pid>
"""

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _spawn(args: list[str], env: dict) -> None:
    subprocess.Popen(
        args, cwd=str(ROOT), env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) |
        getattr(subprocess, "DETACHED_PROCESS", 0) |
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> None:
    old_pid = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    time.sleep(2.5)
    if old_pid:
        subprocess.run(["taskkill", "/PID", str(old_pid), "/T", "/F"],
                       capture_output=True)
    time.sleep(1.0)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONIOENCODING"] = "utf-8"

    if env.get("JARVIS_SURFACE") == "desktop":
        # Masaüstü kullanıcısı — pencereyi geri aç
        _spawn([sys.executable, "-m", "jarviscore.desktop"], env)
    else:
        # Tarayıcı kullanıcısı — yalnızca sunucuyu ayağa kaldır;
        # beklenmedik pywebview penceresi açılmasın.
        _spawn([sys.executable, "-m", "uvicorn",
                "jarviscore.server.app:app",
                "--host", "127.0.0.1", "--port", "8765"], env)


if __name__ == "__main__":
    main()
