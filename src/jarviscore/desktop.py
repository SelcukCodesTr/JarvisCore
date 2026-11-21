"""JarvisCore masaüstü kabuğu — pywebview (Edge WebView2) penceresi.

Tarayıcı değil, uygulama penceresi açar. uvicorn'u kendi içinde başlatır;
port zaten doluysa (ör. baslat.bat çalışıyorsa) mevcut sunucuya bağlanır.

Çalıştırma: `python -m jarviscore.desktop` veya `masaustu.bat`
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

HOST, PORT = "127.0.0.1", 8765
URL = f"http://{HOST}:{PORT}"


def _port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _wait_server(timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _port_open(HOST, PORT):
            return True
        time.sleep(0.25)
    return False


def _serve() -> None:
    import uvicorn
    from jarviscore.server.app import app
    config = uvicorn.Config(app, host=HOST, port=PORT,
                            log_level="warning", access_log=False)
    uvicorn.Server(config).run()


def main() -> None:
    # Yeniden başlatma yardımcısı bunu görüp masaüstü penceresini
    # geri açar; tarayıcı başlatmalarında (baslat.bat/uvicorn) pencere
    # açılmaz — yalnızca sunucu yeniden başlar.
    os.environ["JARVIS_SURFACE"] = "desktop"
    started_here = False
    if not _port_open(HOST, PORT):
        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        started_here = True
        if not _wait_server():
            print("Sunucu başlatılamadı.", file=sys.stderr)
            sys.exit(1)

    import webview
    webview.create_window(
        "JarvisCore",
        URL,
        width=1360,
        height=860,
        min_size=(960, 640),
        text_select=True,
    )
    # Pencere kapanınca uygulama da kapansın (sunucu thread'i daemon)
    webview.start()
    if started_here:
        # uvicorn thread'ine nazikçe durma şansı ver
        time.sleep(0.5)


if __name__ == "__main__":
    main()
