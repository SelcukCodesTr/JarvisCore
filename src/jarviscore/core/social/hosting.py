"""Yerel medya dosyasını geçici public URL'e taşıma.

Instagram ve TikTok API'leri medya için public URL ister; JarvisCore
lokal çalıştığı için dosyalar üçüncü taraf host'a yüklenir.

Gizlilik notu: dosya host üzerinde public olur — `social.media_host`
ayarını "none" yaparak bu yolu kapatabilirsin (o zaman post için
hazır media_urls vermen gerekir).

Desteklenen host: catbox.moe (anahtarsız, ~200MB limit).
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

_CATBOX = "https://catbox.moe/user/api.php"
_MAX_BYTES = 200 * 1024 * 1024
_cache: dict[str, str] = {}   # path+mtime → url (oturum içi)


def ensure_public(path: str | Path) -> str:
    """Dosya için public URL döndür; başarısızsa istisna fırlatır."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    key = f"{p}|{p.stat().st_mtime_ns}"
    if key in _cache:
        return _cache[key]
    if p.stat().st_size > _MAX_BYTES:
        raise ValueError(f"Dosya çok büyük ({p.stat().st_size/1e6:.0f} MB "
                         f"> {_MAX_BYTES/1e6:.0f} MB)")
    boundary = "----jcboundary7f3a9c"
    fname = p.name.replace('"', "")
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="reqtype"\r\n\r\n'
        "fileupload\r\n"
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="fileToUpload"; '
        f'filename="{fname}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + p.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        _CATBOX, data=body,
        headers={"Content-Type":
                 f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        url = r.read().decode("utf-8", "replace").strip()
    if not url.startswith("http"):
        raise RuntimeError(f"Host yanıtı URL değil: {url[:120]}")
    _cache[key] = url
    return url
