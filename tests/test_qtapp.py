"""qtapp masaüstü kabuğu testleri.

Not: MainWindow örneği QtWebEngine içerir — offscreen'de interpreter
kapanışında access violation üretir. Bu yüzden pencere testleri ayrı
bir alt-süreçte `os._exit(0)` ile koşturulur (Qt teardown atlanır);
süreç çökmesi test sürecini etkilemez.
"""
import os
import socket
import subprocess
import sys
import textwrap

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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
    monkeypatch.setattr(qtapp, "PORT", port)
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
    icon2 = MainWindow._badge_icon(stub, 250)  # min(n,99) taşmaz
    assert isinstance(icon2, QIcon)


_MAINWINDOW_SMOKE = textwrap.dedent("""
    import os, sys
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, {src!r})
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QSettings
    import tempfile
    app = QApplication([])
    from jarviscore.qtapp.main_window import MainWindow
    ini = os.path.join(tempfile.mkdtemp(), "qt.ini")
    MainWindow._settings = lambda self: QSettings(
        ini, QSettings.Format.IniFormat)
    w = MainWindow()
    icon = w._badge_icon(5)
    assert not icon.isNull()
    assert w._status_dock is not None
    geo = w.saveGeometry()
    assert geo and len(geo) > 0
    w.resize(1000, 700)
    w._settings().setValue("geometry", w.saveGeometry())
    w._restore_geometry()
    assert w.width() > 0
    # canli sunucu varsa durum yenileme dock etiketlerini doldurur
    w._refresh_status()
    w._refresh_pending_badge()
    w._refresh_telemetry()
    assert isinstance(w._st_model.text(), str)  # hata firlatmamali
    print("MAINWINDOW_SMOKE_OK")
    sys.stdout.flush()
    os._exit(0)   # Qt teardown crash'ini atla
""")


def test_mainwindow_smoke_subprocess():
    """MainWindow'un ayağa kalktığını alt-süreçte doğrular."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    code = _MAINWINDOW_SMOKE.format(src=os.path.join(ROOT, "src"))
    r = subprocess.run([sys.executable, "-c", code],
                       capture_output=True, text=True,
                       timeout=120, env=env, cwd=ROOT)
    # Marker, tüm assert'lerden SONRA basılır — teardown'daki Qt
    # access-violation'ı (0xC0000005) smoke sonucunu geçersiz kılmaz.
    assert "MAINWINDOW_SMOKE_OK" in r.stdout, r.stderr[-2000:]


_TRAY_SMOKE = textwrap.dedent("""
    import os, sys
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, {src!r})
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QSettings, QEvent
    import tempfile
    app = QApplication([])
    from jarviscore.qtapp.main_window import MainWindow
    ini = os.path.join(tempfile.mkdtemp(), "qt.ini")
    MainWindow._settings = lambda self: QSettings(
        ini, QSettings.Format.IniFormat)
    w = MainWindow()
    # offscreen'de tepsi yok — varmis gibi isaretle (closeEvent yalnizca
    # varligini kontrol eder)
    w._tray = object()
    w.show()
    assert w.isVisible()
    # X butonu → tepsiye gizlenme, surec/cikis yok
    w.close()
    assert not w.isVisible(), "pencere gizlenmedi"
    assert not getattr(w, "_quitting", False), "kapanis isareti dustu"
    # tekrar goster + tekrar kapat — durum bozulmamali
    w._tray_show()
    assert w.isVisible()
    w.close()
    assert not w.isVisible()
    # tepsi "Cikis" yolu → gercek cikis isareti
    w._real_quit()
    assert w._quitting is True
    print("TRAY_SMOKE_OK")
    sys.stdout.flush()
    os._exit(0)
""")


def test_mainwindow_tray_close_subprocess():
    """X=tepsiye gizlen, tepsi menusu=cikis davranisini dogrular."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    code = _TRAY_SMOKE.format(src=os.path.join(ROOT, "src"))
    r = subprocess.run([sys.executable, "-c", code],
                       capture_output=True, text=True,
                       timeout=120, env=env, cwd=ROOT)
    assert "TRAY_SMOKE_OK" in r.stdout, r.stderr[-2000:]
