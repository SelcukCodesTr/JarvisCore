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


def _kill_pid(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                   capture_output=True)


def _port_listener_pid(port: int) -> int | None:
    """netstat'tan port'u dinleyen PID'i bulur (LISTENING satırı)."""
    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True,
                             text=True, timeout=15).stdout
    except Exception:
        return None
    for line in out.splitlines():
        parts = line.split()
        # TCP  127.0.0.1:8765  0.0.0.0:0  LISTENING  1234
        if len(parts) >= 5 and parts[0] == "TCP" and parts[3] == "LISTENING":
            if parts[1].endswith(f":{port}"):
                try:
                    return int(parts[4])
                except ValueError:
                    return None
    return None


def _sweep_stray_servers(me_pid: int) -> None:
    """Port 8765'i tutan HER süreci ve cmdline'ında jarviscore.server.app
    geçen diğer python süreçlerini kapatır.

    Eskiden yalnızca old_pid öldürülüyordu: dinleyiciyi kaybedip hayatta
    kalan zombi uvicorn'lar (port'suz 60MB'lık süreçler) ve yarışla
    açılan çift sunucular birikiyordu.
    """
    pids = set()
    lp = _port_listener_pid(8765)
    if lp:
        pids.add(lp)
    # dinleyicisi kalmamış zombiler için cmdline taraması
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe' "
             "or Name='pythonw.exe'\" | "
             "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=30).stdout
        import json
        procs = json.loads(out) if out.strip() else []
        if isinstance(procs, dict):
            procs = [procs]
        for p in procs:
            pid = p.get("ProcessId")
            cmd = p.get("CommandLine") or ""
            if (pid and pid != me_pid and pid != os.getpid()
                    and ("jarviscore.server.app" in cmd
                         or "jarviscore.desktop" in cmd)):
                pids.add(pid)
    except Exception:
        pass
    for pid in pids:
        _kill_pid(pid)


def main() -> None:
    old_pid = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    time.sleep(2.5)
    if old_pid:
        _kill_pid(old_pid)
    time.sleep(1.0)
    _sweep_stray_servers(os.getpid())
    time.sleep(0.5)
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
