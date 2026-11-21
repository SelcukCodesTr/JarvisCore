"""JarvisCore PySide6 masaüstü uygulaması.

Sunucuyu (FastAPI/uvicorn) kendi içinde başlatır, port doluysa mevcut
sunucuya bağlanır ve arayüzü native Qt penceresinde açar.

Çalıştırma: `python -m jarviscore.qtapp` veya `qt.bat`
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

HOST, PORT = "127.0.0.1", 8765
URL = f"http://{HOST}:{PORT}"


def _port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _wait_server(timeout: float = 30.0) -> bool:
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
    os.environ.setdefault("JARVIS_SURFACE", "qt")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

    started_here = False
    if not _port_open(HOST, PORT):
        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        started_here = True
        if not _wait_server():
            print("Sunucu başlatılamadı.", file=sys.stderr)
            sys.exit(1)

    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication
    from jarviscore.qtapp.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("JarvisCore")
    app.setOrganizationName("JarvisCore")

    # Tek örnek kilidi — ikinci başlatma ilk pencereyi öne getirir
    sock = QLocalSocket()
    sock.connectToServer("JarvisCore-singleton")
    if sock.waitForConnected(300):
        sock.disconnectFromServer()
        print("JarvisCore zaten çalışıyor.", file=sys.stderr)
        sys.exit(0)
    server = QLocalServer()
    QLocalServer.removeServer("JarvisCore-singleton")  # bayat soket kalırsa
    server.listen("JarvisCore-singleton")

    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
