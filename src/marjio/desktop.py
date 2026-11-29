"""Marjio masaüstü kabuğu — pywebview (Edge WebView2) penceresi.

Tarayıcı değil, uygulama penceresi açar. uvicorn'u kendi içinde başlatır;
port zaten doluysa (ör. baslat.bat çalışıyorsa) mevcut sunucuya bağlanır.

Çalıştırma: `Marjio.bat` veya `python -m marjio.desktop`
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


def _wait_server(timeout: float = 120.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _port_open(HOST, PORT):
            return True
        time.sleep(0.25)
    return False


def _boot_log(msg: str) -> None:
    """R5 — açılış aşama zamanları data/desktop.log'a (pythonw'da
    stderr desktop.log'a bağlı)."""
    try:
        log = ROOT / "data" / "desktop.log"
        log.parent.mkdir(exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%F %T')} [boot] {msg}\n")
    except Exception:
        pass


def _start_minimized() -> bool:
    """system.start_minimized ayarı — settings.json'u doğrudan okur
    (desktop tarafı marjio.core'u import etmez)."""
    try:
        import json
        p = ROOT / "data" / "settings.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        return bool((data.get("system") or {}).get("start_minimized"))
    except Exception:
        return False


def _serve() -> None:
    import traceback
    _t0 = time.perf_counter()
    try:
        _boot_log("serve thread başladı")
        import uvicorn
        _boot_log(f"uvicorn import {time.perf_counter()-_t0:.2f}s")
        _t1 = time.perf_counter()
        from marjio.server.app import app
        _boot_log(f"app import+init {time.perf_counter()-_t1:.2f}s")
        config = uvicorn.Config(app, host=HOST, port=PORT,
                                log_level="warning", access_log=False)
        _boot_log("uvicorn başlatılıyor")
        uvicorn.Server(config).run()
        _boot_log("uvicorn durdu")
    except Exception:
        # daemon thread'de patlarsa kimse görmez — loga düşür
        try:
            print("[desktop] uvicorn çöktü:\n" + traceback.format_exc(),
                  file=sys.stderr, flush=True)
        except Exception:
            pass


_MUTEX_HANDLE = None
_RAISE_PORT = 47831


def _single_instance() -> bool:
    """Windows named mutex — ikinci kopya açılmasın."""
    global _MUTEX_HANDLE
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, "MarjioDesktop")
        if not handle:
            return True
        _MUTEX_HANDLE = handle  # süreç boyu canlı kalmalı
        return kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return False


def _try_raise_existing() -> bool:
    """Çalışan örnek varsa ona 'pencereyi göster' sinyali gönder.

    Eski örnek 'shown' ile onaylarsa True döner — pencerenin gerçekten
    geri geldiği doğrulanmış olur. Onay yoksa False: örnek zombi olabilir,
    çağıran yine de pencere açmayı denemelidir."""
    try:
        with socket.create_connection(("127.0.0.1", _RAISE_PORT),
                                      timeout=1.0) as s:
            s.sendall(b"raise")
            s.settimeout(1.5)
            try:
                return s.recv(16) == b"shown"
            except OSError:
                return False
    except OSError:
        return False


def _raise_listener(window) -> None:
    """İkinci başlatmalarda gelen 'raise' bağlantılarını dinler."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    # Bind'i birkaç kez dene — önceki örnek yeni ölürken port kısa süre
    # meşgul kalabilir; tek denemede vazgeçmek raise yolunu kalıcı öldürür.
    for _ in range(20):
        try:
            srv.bind(("127.0.0.1", _RAISE_PORT))
            break
        except OSError:
            time.sleep(0.5)
    else:
        _boot_log("raise portu bind edilemedi — ikinci açılışlar "
                  "pencere gösteremez")
        srv.close()
        return
    srv.listen(4)
    srv.settimeout(1.0)
    while True:
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            continue
        except OSError:
            return
        try:
            conn.recv(64)
        except OSError:
            pass
        try:
            window.show()
            window.restore()
            conn.sendall(b"shown")
        except Exception:
            pass
        finally:
            conn.close()


def _fix_pythonw_streams() -> None:
    """pythonw'da sys.stdout/sys.stderr None olur — uvicorn/logging
    bunlara yazmaya çalışınca serve thread'i sessizce ölüyor ve
    port hiç açılmıyor ('açılmıyor' sorunu). Akışları log dosyasına
    bağla; bir şeyler patlarsa data/desktop.log'a düşer."""
    if sys.stderr is not None and sys.stdout is not None:
        return
    try:
        log = ROOT / "data" / "desktop.log"
        log.parent.mkdir(exist_ok=True)
        if log.exists() and log.stat().st_size > 1_000_000:
            log.write_text("", encoding="utf-8")
        f = open(log, "a", encoding="utf-8", buffering=1)
        if sys.stderr is None:
            sys.stderr = sys.__stderr__ = f
        if sys.stdout is None:
            sys.stdout = sys.__stdout__ = f
    except Exception:
        try:
            dn = open(os.devnull, "w")
            sys.stderr = sys.__stderr__ = dn
            sys.stdout = sys.__stdout__ = dn
        except Exception:
            pass


def main() -> None:
    _fix_pythonw_streams()
    # Yeniden başlatma yardımcısı bunu görüp masaüstü penceresini
    # geri açar; tarayıcı başlatmalarında (baslat.bat/uvicorn) pencere
    # açılmaz — yalnızca sunucu yeniden başlar.
    os.environ["MARJIO_SURFACE"] = "desktop"
    # Önce çalışan örneğe 'yükselt' dene ve onayını bekle. Onay gelmezse
    # (zombi süreç / ölü dinleyici) yine de pencere aç — backend zaten
    # çalışıyorsa aynı sunucuya bağlanılır, çift sunucu başlamaz.
    # Mutex varlığı artık açılışı engellemez; tek kopya garantisi raise
    # onayı + port kontrolüyle sağlanır.
    if _try_raise_existing():
        return
    _single_instance()  # handle'ı canlı tut; varlığı engel değil
    started_here = False
    if not _port_open(HOST, PORT):
        _boot_t = time.perf_counter()
        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        started_here = True
        if not _wait_server():
            print("Sunucu başlatılamadı.", file=sys.stderr)
            sys.exit(1)
        _boot_log(f"port {PORT} açık — "
                  f"{time.perf_counter() - _boot_t:.2f}s")

    import webview
    window = webview.create_window(
        "Marjio",
        URL,
        width=1360,
        height=860,
        min_size=(960, 640),
        text_select=True,
    )

    threading.Thread(target=_raise_listener, args=(window,),
                     daemon=True).start()
    _start_global_hotkey(window)

    # Tepsi simgesi: X'e basınca pencere kapanmasın, tepsiye küçülsün.
    # pystray kurulu değilse eski davranış (X = gerçekten çık).
    tray_ok = _start_tray(window)
    if tray_ok:
        def _on_closing() -> bool:
            if _QUIT["v"]:
                return True
            try:
                window.hide()
            except Exception:
                pass
            return False  # kapanmayı iptal et
        window.events.closing += _on_closing
        # start_minimized: ilk gösterimde bir kez gizle — tepsi
        # "Göster" ile geri açılır. Bayrak tek atımlık: sonraki
        # gösterimlerde (kullanıcı Göster'e basınca) tekrar gizlemez.
        if _start_minimized():
            _auto = {"v": True}

            def _autohide(sender):
                if _auto["v"]:
                    _auto["v"] = False
                    try:
                        window.hide()
                    except Exception:
                        pass
            window.events.shown += _autohide

    # Pencere kapanınca uygulama da kapansın (sunucu thread'i daemon)
    webview.start()
    if started_here:
        # uvicorn thread'ine nazikçe durma şansı ver
        time.sleep(0.5)


_QUIT = {"v": False}


def _start_global_hotkey(window) -> None:
    """Ctrl+Alt+J — her yerden pencereyi öne getirir (Windows).

    RegisterHotKey, çağıran thread'in mesaj kuyruğuna WM_HOTKEY postalar;
    bu yüzden ayrı bir thread'de GetMessageW döngüsü çalıştırılır.
    Kısayol başka uygulama tarafından kullanılıyorsa sessizce atlanır.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        HOTKEY_ID = 0xA017
        WM_HOTKEY = 0x0312
        MOD_CONTROL_ALT = 0x0003
        VK_J = 0x4A

        def _pump() -> None:
            if not user32.RegisterHotKey(None, HOTKEY_ID,
                                         MOD_CONTROL_ALT, VK_J):
                return
            msg = wintypes.MSG()
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                        try:
                            window.show()
                            window.restore()
                        except Exception:
                            pass
            finally:
                user32.UnregisterHotKey(None, HOTKEY_ID)

        threading.Thread(target=_pump, daemon=True).start()
    except Exception:
        pass


def _tray_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([4, 4, 60, 60], fill=(30, 144, 255, 255))
    try:
        d.text((24, 16), "J", fill=(255, 255, 255, 255))
    except Exception:
        pass
    return img


def _start_tray(window) -> bool:
    """pystray tepsi simgesi — Göster / Çıkış menüsü. Başarılıysa True."""
    try:
        import pystray
    except ImportError:
        return False

    def _show(icon=None, item=None):
        try:
            window.show()
            window.restore()
        except Exception:
            pass

    def _quit(icon, item):
        _QUIT["v"] = True
        # window.destroy() pywebview'de UI thread dışından çağrılırsa
        # bazen yok sayılır ve süreç zombi kalır → sonraki açılışlar
        # 'raise' alıp çıkıyor, pencere bir daha gelmiyor. Son çare
        # olarak kısa bir timer ile sert çıkış.
        def _hard_exit():
            time.sleep(1.5)
            os._exit(0)
        threading.Thread(target=_hard_exit, daemon=True).start()
        try:
            icon.stop()
        except Exception:
            pass
        try:
            window.destroy()
        except Exception:
            pass

    menu = pystray.Menu(
        pystray.MenuItem("Göster", _show, default=True),
        pystray.MenuItem("Çıkış", _quit),
    )
    icon = pystray.Icon("Marjio", _tray_image(), "Marjio", menu)
    try:
        threading.Thread(target=icon.run, daemon=True).start()
    except Exception:
        return False
    return True


if __name__ == "__main__":
    main()
