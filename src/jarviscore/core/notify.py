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


def toast(title: str, body: str, timeout: int = 15) -> bool:
    """Windows toast bildirimi göster. Başarısızsa False.

    Önce win11toast (Win11-native, güvenilir) denenir; paket yoksa
    PowerShell WinRT yoluna düşer. İkisi de sessizce başarısız olabilir —
    Windows tarafında bildirimler kapalıysa hiçbir yol göstermez."""
    if sys.platform != "win32":
        return False
    try:
        from win11toast import toast as _w11
        _w11(title[:60], body[:200])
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
