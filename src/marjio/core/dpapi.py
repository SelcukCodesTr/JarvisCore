"""Windows DPAPI sarmalayıcı — disk sırrı koruması (ortak).

`CryptProtectData`/`CryptUnprotectData` ctypes ile çağrılır; şifreli
metin `dpapi:` + base64 önekiyle saklanır. Aynı Windows kullanıcısı +
makine dışında çözülemez. Windows dışı ortamda veya herhangi bir
hatada `protect` düz metin döner, `unprotect` girişi olduğu gibi
bırakır — şifreleme her zaman opsiyoneldir, asla veri kaybettirmez.
"""
from __future__ import annotations

import base64
import ctypes
import os
from ctypes import wintypes

DPAPI_PREFIX = "dpapi:"
# Depo başına ayrı entropi — bir deponun blob'u diğerinde çözülmez.
# Eski kayıtların çözülmesi için her depo KENDİ entropisini korumalı.
DPAPI_ENTROPY = b"marjio-secretstore-v1"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(len(data),
                      ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    return blob, buf


def _crypt(data: bytes, *, protect: bool,
           entropy: bytes = DPAPI_ENTROPY) -> bytes | None:
    """DPAPI koruma/çözme; Windows değilse veya hata → None."""
    if os.name != "nt" or not data:
        return None
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        kernel32.LocalFree.restype = wintypes.HLOCAL
        in_blob, in_buf = _blob(data)
        ent_blob, ent_buf = _blob(entropy)
        out_blob = _DATA_BLOB()
        # CryptProtectData ve CryptUnprotectData aynı 7 parametreli
        # imzayı paylaşır: (in, descr, entropy, reserved, prompt,
        # flags, out).
        fn = (crypt32.CryptProtectData if protect
              else crypt32.CryptUnprotectData)
        fn.argtypes = [ctypes.POINTER(_DATA_BLOB), wintypes.LPWSTR,
                       ctypes.POINTER(_DATA_BLOB), wintypes.LPVOID,
                       wintypes.LPVOID, wintypes.DWORD,
                       ctypes.POINTER(_DATA_BLOB)]
        fn.restype = wintypes.BOOL
        ok = fn(ctypes.byref(in_blob), None, ctypes.byref(ent_blob),
                None, None, 0, ctypes.byref(out_blob))
        if not ok:
            return None
        try:
            raw = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)
        return raw
    except Exception:  # noqa: BLE001 — DPAPI her zaman opsiyonel
        return None


def protect(value: str, *, entropy: bytes = DPAPI_ENTROPY) -> str:
    """Düz metni diskte saklanacak biçime çevirir.

    DPAPI başarısızsa/Windows dışındaysa değeri OLDUĞU GİBİ döner —
    şifreleme asla veri kaybettirmez, sadece koruma sağlar.
    """
    v = str(value or "")
    enc = _crypt(v.encode("utf-8"), protect=True, entropy=entropy)
    if enc is None:
        return v
    return DPAPI_PREFIX + base64.b64encode(enc).decode("ascii")


def unprotect(value: str, *,
              entropy: bytes = DPAPI_ENTROPY) -> str:
    """`dpapi:` önekli değeri çözer; düz metin/başarısızlıkta olduğu
    gibi döner (eski kayıtlar ve Windows-dışı dosyalarla uyum).
    Çözülemeyen dpapi: değeri BOŞ döner — sır sızdırmaktansa
    kimlik doğrulama başarısız olsun."""
    v = str(value or "")
    if not v.startswith(DPAPI_PREFIX):
        return v
    try:
        raw = _crypt(base64.b64decode(v[len(DPAPI_PREFIX):]),
                     protect=False, entropy=entropy)
        return raw.decode("utf-8") if raw else ""
    except Exception:  # noqa: BLE001
        return ""
