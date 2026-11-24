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


def _eprint(msg: str) -> None:
    """pythonw'da sys.stderr None olur — güvenli yazım."""
    try:
        if sys.stderr is not None:
            print(msg, file=sys.stderr)
    except Exception:
        pass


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
            _eprint("Sunucu başlatılamadı.")
            sys.exit(1)

    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication
    from jarviscore.qtapp.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("JarvisCore")
    app.setOrganizationName("JarvisCore")

    from jarviscore.qtapp import theme
    theme.apply(app)

    # Tek örnek kilidi — ikinci başlatma ilk pencereyi öne getirir.
    # pythonw'da stderr yok; "zaten çalışıyor" mesajı kaybolmasın diye
    # soket üzerinden "raise" gönderilir, ilk örnek pencereyi yükseltir.
    sock = QLocalSocket()
    sock.connectToServer("JarvisCore-singleton")
    if sock.waitForConnected(300):
        sock.write(b"raise")
        sock.flush()
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        sys.exit(0)
    server = QLocalServer()
    QLocalServer.removeServer("JarvisCore-singleton")  # bayat soket kalırsa
    server.listen("JarvisCore-singleton")

    tray_only = "--tray" in sys.argv or "--minimized" in sys.argv
    win = MainWindow()

    def _on_second_instance() -> None:
        try:
            win.showNormal()
            win.raise_()
            win.activateWindow()
        except Exception:
            pass

    server.newConnection.connect(_on_second_instance)
    if tray_only:
        # pencere hiç gösterilmez — yalnızca tepsi simgesi çalışır
        win.hide()
    else:
        win.show()

    _install_global_hotkey(win)
    sys.exit(app.exec())


def _install_global_hotkey(win) -> None:
    """Ctrl+Alt+J — her yerden pencereyi öne getirir (Windows).
    RegisterHotKey + native event filter; başarısızsa sessizce atlanır."""
    try:
        import ctypes
        from ctypes import wintypes
        from PySide6.QtCore import QAbstractNativeEventFilter

        user32 = ctypes.windll.user32
        HOTKEY_ID = 0xA017
        WM_HOTKEY = 0x0312
        if not user32.RegisterHotKey(None, HOTKEY_ID, 0x0003, 0x4A):
            return  # başka uygulama kullanıyor

        class _Filter(QAbstractNativeEventFilter):
            def nativeEventFilter(self, eventType, message):  # noqa: N802
                try:
                    msg = wintypes.MSG.from_address(int(message))
                    if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                        win._tray_show()
                except Exception:
                    pass
                return False, 0

        filt = _Filter(win)
        app_instance = win.qApp
        app_instance.installNativeEventFilter(filt)
        win._hotkey_filter = filt  # çöp toplayıcıya karşı referans
        win._hotkey_registered = True
    except Exception:
        pass


if __name__ == "__main__":
    main()
