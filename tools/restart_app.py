"""Marjio yeniden başlatma yardımcısı.

/api/system/restart tarafından ayrı süreç olarak başlatılır.
İki aşamalıdır — taskkill /T tüm alt süreç ağacını öldürdüğü için
yardımcı, eski sürecin çocuğu olarak kalırsa kendini de öldürür:

1. Başlatıcı (bu betiğin ilk örneği): işi hemen yetim bir "worker"a
   devreder ve kendisi çıkar. Worker'ın ebeveyni ölünce süreç ağacından
düşer; eski sürecin taskkill /T'si onu yakalayamaz.
2. Worker: bekler → eski süreci + artık sunucuları kapatır → yüzeye
   göre yeniden başlatır (desktop → pywebview, diğer → yalnız uvicorn).

Kullanım: python tools/restart_app.py <eski_pid> [--worker]
"""

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "logs" / "restart.log"


def _log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def _spawn(args: list[str], env: dict,
           detached: bool = True) -> None:
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if detached:
        # Headless süreçler (uvicorn, worker) konsolsuz yetim kalır.
        flags |= (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                  | getattr(subprocess, "DETACHED_PROCESS", 0))
    # detached=False iken DETACHED+NO_WINDOW bayrakları KULLANILMAZ:
    # pywebview penceresi window station'a ihtiyaç duyar — bu
    # bayraklarla spawn edilen marjio.desktop anında ölüyordu
    # (2026-11-30 restart'ta yaşandı: "bırakıldı" log'u sonrası
    # süreç yoktu, port dinlenmiyordu).
    subprocess.Popen(
        args, cwd=str(ROOT), env=env,
        creationflags=flags,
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
    """Port 8765'i tutan HER süreci ve cmdline'ında marjio.server.app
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
                    and ("marjio.server.app" in cmd
                         or "marjio.desktop" in cmd)):
                pids.add(pid)
    except Exception:
        pass
    for pid in pids:
        _kill_pid(pid)


def _respawn(env: dict) -> None:
    env = dict(env)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONIOENCODING"] = "utf-8"

    if env.get("MARJIO_SURFACE") == "desktop":
        # Masaüstü kullanıcısı — pencereyi geri aç. pythonw.exe
        # konsol penceresi açmaz; DETACHED bayrağı kullanılmaz
        # (pywebview window-station ister — _spawn notuna bak).
        pyw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pyw) if pyw.exists() else sys.executable
        _spawn([exe, "-m", "marjio.desktop"], env, detached=False)
    else:
        # Tarayıcı kullanıcısı — yalnızca sunucuyu ayağa kaldır;
        # beklenmedik pywebview penceresi açılmasın.
        _spawn([sys.executable, "-m", "uvicorn",
                "marjio.server.app:app",
                "--host", "127.0.0.1", "--port", "8765"], env)


def _worker(old_pid: int) -> None:
    time.sleep(2.5)
    if old_pid:
        _log(f"eski pid öldürülüyor: {old_pid}")
        _kill_pid(old_pid)
    time.sleep(1.0)
    _sweep_stray_servers(os.getpid())
    time.sleep(0.5)
    surface = os.environ.get("MARJIO_SURFACE", "?")
    _log(f"yeniden başlatılıyor (surface={surface})")
    _respawn(dict(os.environ))
    _log("bırakıldı")


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    old_pid = int(args[0]) if args else 0
    if "--worker" not in sys.argv:
        # Başlatıcı: işi yetim worker'a devret ve hemen çık.
        # Böylece eski sürecin taskkill /T'si worker'ı yakalayamaz —
        # worker'ın ebeveyni (bu süreç) çoktan ölmüştür.
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        _spawn([sys.executable, str(Path(__file__).resolve()),
                "--worker", str(old_pid)], env)
        _log(f"worker devredildi (old_pid={old_pid})")
        return
    _worker(old_pid)


if __name__ == "__main__":
    main()
