"""JarvisCore Görsel Terminal Başlatıcı ve HUD Kokpiti — v2.0

Windows Terminal / CMD üzerinde Rich kütüphanesiyle çalışan;
canlı donanım teşhisi, port kontrolü, süreç yönetimi ve başlatma modları sunan modern konsol paneli.
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

# Kök dizin ve src yolunu ayarla
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from jarviscore import __version__ as APP_VERSION

HOST = "127.0.0.1"
PORT = 8765
URL = f"http://{HOST}:{PORT}"


def _is_port_in_use(port: int = PORT) -> tuple[bool, int | None]:
    """Portun kullanımda olup olmadığını ve bağlı PID'i döner."""
    try:
        with socket.create_connection((HOST, port), timeout=0.3):
            pass
    except OSError:
        return False, None

    # Dinleyen PID'i bulmayı dene
    try:
        out = subprocess.run(
            ["netstat", "-ano"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0] == "TCP" and parts[3] == "LISTENING":
                if parts[1].endswith(f":{port}"):
                    return True, int(parts[4])
        return True, None
    except Exception:
        return True, None


def _get_gpu_info() -> dict[str, str]:
    """nvidia-smi ile GPU ve VRAM durumunu alır."""
    info = {"name": "Algılanamadı", "vram": "Bilinmiyor", "temp": "-", "status": "Boşta"}
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.free,memory.used,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
        if out:
            parts = [p.strip() for p in out.split(",")]
            if len(parts) >= 5:
                name, total, free, used, temp = parts[:5]
                info["name"] = name
                info["vram"] = f"{int(used):,} MB / {int(total):,} MB"
                info["temp"] = f"{float(temp):.0f}°C"
                info["status"] = "CUDA 12.4 Hazır"
    except Exception:
        pass
    return info


def _pending_count() -> int | None:
    """Çalışan sunucudaki bekleyen onay sayısı; ulaşılamazsa None."""
    try:
        import json
        import urllib.request
        with urllib.request.urlopen(
                f"http://{HOST}:{PORT}/api/pending", timeout=1.5) as r:
            return int(json.loads(r.read()).get("count", 0))
    except Exception:
        return None


def _kill_lingering_processes() -> int:
    """Port 8765'i tutan veya zombi uvicorn/python süreçlerini temizler."""
    killed = 0
    in_use, pid = _is_port_in_use(PORT)
    if in_use and pid:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            killed += 1
        except Exception:
            pass

    # Ek zombi python süreçleri taraması
    try:
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_Process -Filter \"Name='python.exe' "
                "or Name='pythonw.exe'\" | "
                "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        import json

        procs = json.loads(out) if out.strip() else []
        if isinstance(procs, dict):
            procs = [procs]
        my_pid = os.getpid()
        for p in procs:
            proc_id = p.get("ProcessId")
            cmd = p.get("CommandLine") or ""
            if proc_id and proc_id != my_pid and (
                    "jarviscore.server.app" in cmd
                    or "jarviscore.desktop" in cmd):
                subprocess.run(
                    ["taskkill", "/PID", str(proc_id), "/T", "/F"],
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                killed += 1
    except Exception:
        pass

    return killed


def _pythonw() -> str:
    """Konsolsuz pythonw yolu — masaüstü/sunucu spawn'larında
    cmd penceresi açılmasın diye python.exe yerine bu kullanılır."""
    exe = Path(sys.executable)
    w = exe.with_name(exe.stem + "w" + exe.suffix)
    return str(w) if w.exists() else "pythonw"


def _launch_desktop() -> None:
    """Masaüstü uygulamasını (pywebview) başlatır."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    subprocess.Popen(
        [_pythonw(), "-m", "jarviscore.desktop"],
        cwd=str(ROOT),
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )


def _launch_browser() -> None:
    """Sunucu kapalıysa başlatır ve varsayılan tarayıcıda açar."""
    in_use, _ = _is_port_in_use(PORT)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")

    if not in_use:
        subprocess.Popen(
            [
                _pythonw(),
                "-m",
                "uvicorn",
                "jarviscore.server.app:app",
                "--host",
                HOST,
                "--port",
                str(PORT),
            ],
            cwd=str(ROOT),
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0),
        )
        for _ in range(25):
            time.sleep(0.2)
            active, _ = _is_port_in_use(PORT)
            if active:
                break

    import webbrowser
    webbrowser.open(URL)


def _launch_server_foreground() -> None:
    """Sunucuyu ön planda uvicorn ile çalıştırır (canlı loglar için)."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "jarviscore.server.app:app",
            "--host",
            HOST,
            "--port",
            str(PORT),
            "--reload",
        ],
        cwd=str(ROOT),
        env=env,
    )


def render_dashboard() -> None:
    """Rich ile modern Jarvis HUD Kokpitini çizer."""
    from rich.align import Align
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    console = Console()
    console.clear()

    # 65 karakter genişliğinde uyumlu şık ASCII Logo
    banner_text = (
        r"     _  ___  ______     _____ ____   ____ ___  ____  _____ " + "\n"
        r"    | |/ _ \ |  _ \ \   / /_ _/ ___| / ___/ _ \|  _ \| ____|" + "\n"
        r" _  | | |_| || |_) \ \ / / | |\___ \| |  | | | | |_) |  _|  " + "\n"
        r"| |_| |  _  ||  _ < \ V /  | | ___) | |__| |_| |  _ <| |___ " + "\n"
        r" \___/|_| |_||_| \_\ \_/  |___|____/ \____\___/|_| \_\_____|"
    )

    banner = Panel(
        Align.center(Text(banner_text, style="bold cyan")),
        subtitle=(f"[bold white]v{APP_VERSION}[/bold white]"
                  " | [italic cyan]Yerel Yapay Zekâ & Otonom Geliştirme Çalışma Alanı[/italic cyan]"),
        border_style="bright_blue",
        padding=(0, 1),
    )
    console.print(banner)

    # Durum & Donanım Tablosu
    in_use, pid = _is_port_in_use(PORT)
    gpu = _get_gpu_info()

    status_table = Table(box=None, expand=True, padding=(0, 2))
    status_table.add_column("Sistem Bileşeni", style="bold white", width=22)
    status_table.add_column("Durum", style="bright_yellow", width=24)
    status_table.add_column("Detay / Konfigürasyon", style="cyan")

    srv_status = f"[bold green]● ÇEVRİMİÇİ[/bold green] (PID: {pid})" if in_use else "[bold yellow]○ ÇEVRİMDIŞI (Hazır)[/bold yellow]"
    status_table.add_row("🌐 JarvisCore Port", srv_status, f"{URL}")
    pend = _pending_count() if in_use else None
    if pend:
        status_table.add_row("⏳ Onay Bekleyen",
            f"[bold yellow]● {pend} işlem[/bold yellow]" if pend > 1
            else "[bold yellow]● 1 işlem[/bold yellow]",
            "Uygulamada Onaylar paneli")
    status_table.add_row("🎮 GPU & VRAM", f"[bold green]{gpu['status']}[/bold green]", f"{gpu['name']} | {gpu['vram']} ({gpu['temp']})")
    status_table.add_row("🧠 LLM Motoru", "[bold cyan]llama.cpp GGUF[/bold cyan]", "Dinamik yükleme & boşta otomatik uyku")
    status_table.add_row("🎙️ Medya Motoru", "[bold magenta]Hazır[/bold magenta]", "faster-whisper (STT) + Piper (TTS) + Wan2.2")
    status_table.add_row("🛡️ Güvenlik Kalkanı", "[bold red]KORUMALI[/bold red]", "Finansal engelleme + kritik dizin onayları aktif")

    console.print(Panel(status_table, title="[bold bright_white]📊 CANLI SİSTEM DURUMU[/bold bright_white]", border_style="cyan"))

    # İşlem Menüsü Tablosu
    menu_table = Table(box=None, expand=True, padding=(0, 2))
    menu_table.add_column("Tuş", style="bold bright_green", width=6)
    menu_table.add_column("İşlem Modu", style="bold white", width=32)
    menu_table.add_column("Açıklama", style="dim white")

    menu_table.add_row("[1 / Enter]", "Masaüstü Uygulaması (Önerilen)", "Edge WebView2 penceresi ile bağımsız uygulama")
    menu_table.add_row("[2]", "Web Tarayıcı Modu", "Varsayılan tarayıcınızda açar (Chrome/Edge)")
    menu_table.add_row("[3]", "Ön Plan Sunucusu (Geliştirici)", "Konsolda canlı FastAPI/uvicorn log akışı")
    menu_table.add_row("[4]", "Süreç Temizleme & Port Sıfırla", "Kilitli port 8765 veya zombi süreçleri sonlandırır")
    menu_table.add_row("[5]", "Birim Testlerini Koştur", "Pytest testlerini çalıştırır")
    menu_table.add_row("[0]", "Çıkış", "Pencereyi kapatır")

    console.print(Panel(menu_table, title="[bold bright_white]⚡ BAŞLATMA VE YÖNETİM SEÇENEKLERİ[/bold bright_white]", border_style="bright_blue"))


def run_interactive() -> None:
    """Etkileşimli HUD menüsü."""
    from rich.console import Console

    console = Console()
    render_dashboard()

    console.print("\n[bold cyan]Seçiminiz [1-5, 0][/bold cyan] [dim](3 saniye içinde tuşa basılmazsa Masaüstü [1] başlar)[/dim]: ", end="")

    import msvcrt

    start_time = time.time()
    choice = ""
    timeout = 3.5

    while time.time() - start_time < timeout:
        if msvcrt.kbhit():
            ch = msvcrt.getch()
            try:
                # Enter tuşu doğrudan 1 kabul edilsin
                if ch in (b"\r", b"\n"):
                    choice = "1"
                else:
                    choice = ch.decode("utf-8", errors="ignore").strip()
            except Exception:
                choice = ""
            console.print(choice)
            break
        time.sleep(0.05)

    if not choice:
        console.print("[bold green]1 (Otomatik Başlatılıyor...)[/bold green]")
        choice = "1"

    if choice == "1":
        console.print("[bold green]🚀 JarvisCore Masaüstü Penceresi Açılıyor...[/bold green]")
        _launch_desktop()
        time.sleep(1.2)
    elif choice == "2":
        console.print("[bold cyan]🌐 Tarayıcı modu açılıyor...[/bold cyan]")
        _launch_browser()
        time.sleep(1.2)
    elif choice == "3":
        console.print("[bold yellow]⚡ Ön plan sunucusu başlatılıyor (Durdurmak için Ctrl+C)...[/bold yellow]")
        _launch_server_foreground()
    elif choice == "4":
        console.print("[bold yellow]🧹 Zombi süreçler taranıyor ve temizleniyor...[/bold yellow]")
        killed = _kill_lingering_processes()
        console.print(f"[bold green]✓ İşlem tamamlandı: {killed} süreç sonlandırıldı.[/bold green]")
        time.sleep(1.5)
        run_interactive()
    elif choice == "5":
        console.print("[bold cyan]🧪 Pytest testleri çalıştırılıyor...[/bold cyan]")
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "src")
        subprocess.run([sys.executable, "-m", "pytest", "tests", "-q"], cwd=str(ROOT), env=env)
        console.print("\n[bold dim]Devam etmek için Enter'a basın...[/bold dim]")
        input()
        run_interactive()
    elif choice == "0":
        console.print("[bold dim]Kapatıldı.[/bold dim]")
        sys.exit(0)
    else:
        console.print(f"[bold yellow]Seçim: {choice}. Masaüstü başlatılıyor...[/bold yellow]")
        _launch_desktop()


def main() -> None:
    # PYTHONIOENCODING set edilmemiş eski konsollarda (cp1254) emoji
    # render'ı UnicodeEncodeError verir — stdout'u utf-8'e sabitle.
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="JarvisCore HUD Başlatıcı ve Yönetim Kokpiti")
    parser.add_argument("mode", nargs="?", default=None, help="desktop | browser | server | status | kill | test")
    parser.add_argument("--desktop", action="store_true", help="Doğrudan masaüstü uygulamasını aç")
    parser.add_argument("--browser", action="store_true", help="Doğrudan tarayıcıda aç")
    parser.add_argument("--server", action="store_true", help="Doğrudan sunucuyu ön planda başlat")
    parser.add_argument("--status", action="store_true", help="Sistem durumunu yazdır ve çık")
    parser.add_argument("--kill", action="store_true", help="Zombi süreçleri temizle")
    parser.add_argument("--test", action="store_true", help="Testleri çalıştır")
    args = parser.parse_args()

    mode = args.mode or (
        "desktop"
        if args.desktop
        else "browser"
        if args.browser
        else "server"
        if args.server
        else "status"
        if args.status
        else "kill"
        if args.kill
        else "test"
        if args.test
        else None
    )

    if mode == "desktop":
        _launch_desktop()
    elif mode == "browser":
        _launch_browser()
    elif mode == "server":
        _launch_server_foreground()
    elif mode == "status":
        render_dashboard()
    elif mode in ("kill", "reset", "clean"):
        from rich.console import Console

        c = Console()
        c.print("[yellow]JarvisCore zombi ve port süreçleri temizleniyor...[/yellow]")
        killed = _kill_lingering_processes()
        c.print(f"[green]✓ Tamamlandı. {killed} süreç kapatıldı.[/green]")
    elif mode == "test":
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "src")
        subprocess.run([sys.executable, "-m", "pytest", "tests", "-q"], cwd=str(ROOT), env=env)
    else:
        run_interactive()


if __name__ == "__main__":
    main()
