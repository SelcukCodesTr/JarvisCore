"""qtapp masaüstü kabuğu testleri — offscreen Qt ile.

Ağır parçalar (QWebEngineView, pencere yaşam döngüsü) kapsam dışı;
saf yardımcılar ve rozet ikonu doğrulanır.
"""
import os
import socket
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_fmt_mb():
    from jarviscore.qtapp.main_window import MainWindow
    assert MainWindow._fmt_mb(1234) == "1.234 MB"
    assert MainWindow._fmt_mb(0) == "0 MB"
    assert MainWindow._fmt_mb(None) == "—"
    assert MainWindow._fmt_mb("bozuk") == "—"


def test_port_open_and_wait(monkeypatch):
    from jarviscore.qtapp import app as qtapp
    _port_open = qtapp._port_open
    _wait_server = qtapp._wait_server
    # Kapalı port → False
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    assert _port_open("127.0.0.1", port) is False
    # Açık port → True
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    open_port = srv.getsockname()[1]
    try:
        assert _port_open("127.0.0.1", open_port) is True
    finally:
        srv.close()
    # Kapalı porta yönlendir → kısa timeout'ta False
    monkeypatch.setattr(qtapp, "HOST", "127.0.0.1")
    monkeypatch.setattr(qtapp, "PORT", port)  # az önce kapattığımız port
    assert _wait_server(timeout=0.3) is False


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


def test_badge_icon(qapp):
    """_badge_icon rozet üretir — stub self ile (ağsız)."""
    from types import SimpleNamespace
    from PySide6.QtGui import QIcon
    from jarviscore.qtapp.main_window import MainWindow
    stub = SimpleNamespace(_base_icon=None,
                           windowIcon=lambda: QIcon())
    icon = MainWindow._badge_icon(stub, 7)
    assert isinstance(icon, QIcon)
    assert not icon.isNull()
    # 99+ taşmasın diye min(n,99)
    icon2 = MainWindow._badge_icon(stub, 250)
    assert isinstance(icon2, QIcon)
