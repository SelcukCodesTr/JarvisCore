"""İşletim sistemi bildirimi — Windows toast.

Harici bağımlılık yok: PowerShell + Windows.UI.Notifications (Win10/11
dahili). Başarısız olursa sessizce False döner — uygulama akışı
asla kesilmez.
"""

from __future__ import annotations

import subprocess
import sys

_APP_ID = ("{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}"
           "\\WindowsPowerShell\\v1.0\\powershell.exe")
_AUMID = "JarvisCore"
_aumid_done = False


def _ensure_aumid() -> None:
    """AUMID'i HKCU registry'sine kaydet — Windows toast bildirim
    iznini AUMID başına hatırlar; kayıtsız AUMID'de her açılışta
    'bildirim göndermek istiyor' izni sorabiliyor."""
    global _aumid_done
    if _aumid_done or sys.platform != "win32":
        return
    _aumid_done = True
    try:
        import winreg
        key = winreg.CreateKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Classes\AppUserModelId\JarvisCore")
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ,
                          "JarvisCore")
        winreg.CloseKey(key)
    except Exception:
        pass


def _toast_ps(title: str, body: str) -> str:
    # XML'de kaçış
    def esc(s: str) -> str:
        return (s.replace("&", "&amp;").replace("<", "&lt;")
                 .replace(">", "&gt;").replace('"', "&quot;"))
    xml = ("<?xml version=\"1.0\" encoding=\"utf-8\"?>"
           "<toast><visual><binding template=\"ToastGeneric\">"
           f"<text>{esc(title)}</text><text>{esc(body)}</text>"
           "</binding></visual>"
           "<audio src=\"ms-winsoundevent:Notification.Default\" "
           "silent=\"false\"/></toast>")
    # XML'i base64leyip PowerShell'e gömüyoruz — tırnak kaçışı yok.
    import base64
    b64 = base64.b64encode(xml.encode("utf-8")).decode()
    ps = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] | Out-Null
$xmlText = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}'))
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($xmlText)
$t = New-Object Windows.UI.Notifications.ToastNotification $xml
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{_APP_ID}').Show($t)
"""
    return ps


def _raise_desktop() -> None:
    """Çalışan masaüstü örneğine 'pencereyi göster' sinyali gönder.

    desktop.py 127.0.0.1:47831'de dinler; uygulama kapalıysa sessizce
    başarısız olur — toast aksiyonu asla hata üretmez."""
    try:
        import socket
        with socket.create_connection(("127.0.0.1", 47831),
                                      timeout=1.0) as s:
            s.sendall(b"raise")
    except OSError:
        pass


def toast(title: str, body: str, timeout: int = 15,
          action_label: str | None = None) -> bool:
    """Windows toast bildirimi göster. Başarısızsa False.

    `action_label` verilirse toast'a tıklanabilir buton eklenir; basılınca
    çalışan masaüstü pencere öne getirilir (raise sinyali)."""
    if sys.platform != "win32":
        return False
    _ensure_aumid()
    try:
        from win11toast import toast as _w11
        kw = {}
        if action_label:
            kw["buttons"] = [{
                "activationType": "foreground",
                "arguments": "",
                "content": action_label[:20],
            }]
            kw["on_click"] = lambda *a: _raise_desktop()
        # win11toast varsayılanı on_dismissed/on_failed=print — her
        # toast kapanışında stdout'a tuple basıp desktop.log'u
        # dolduruyor; sustur
        kw.setdefault("on_click", lambda *a: None)
        kw.setdefault("on_dismissed", lambda *a: None)
        kw.setdefault("on_failed", lambda *a: None)
        # Ayrı AppUserModelID: varsayılan 'Python' tüm python
        # uygulamalarıyla çakışıp Windows bildirim iznini hatırlamıyor
        # — her açılışta izin soruyordu. Kararlı kimlik = kalıcı izin.
        kw.setdefault("app_id", _AUMID)
        _w11(title[:60], body[:200], **kw)
        return True
    except ImportError:
        pass
    except Exception:
        pass
    try:
        ps = _toast_ps(title, body)
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except Exception:
        return False
