"""TurkishNLP sarmalayıcısı — heceleme, kelime kökü, sınır düzeltme.

``turkishnlp`` paketi saf Python'dur (harici model yok); ilk kullanımda
kelime verisini ``download()`` ile indirir. Paket veya veri yoksa tüm
fonksiyonlar None döner — çağıran taraf mevcut ``core/turkish.py``
doğrulayıcısına düşer.

Kelimeler paketin site-packages dizinine iner; ``JARVIS_TNLP_DATA``
ortam değişkeniyle farklı dizin kullanılabilir.
"""

from __future__ import annotations

import os
from typing import Any

_tn: Any = None
_load_err: str | None = None
_tried = False


def _load():
    global _tn, _load_err, _tried
    if _tried:
        return _tn is not None
    _tried = True
    try:
        from turkishnlp.detector import TurkishNLP  # noqa: PLC0415
        _tn = TurkishNLP()
        try:
            _tn.create_word_set()   # words.pkl yoksa sessizce geç
        except Exception:  # noqa: BLE001 — veri sonra da gelebilir
            pass
        return True
    except Exception as e:  # noqa: BLE001 — opsiyonel bağımlılık
        _load_err = str(e)[:200]
        return False


def available() -> bool:
    return _load()


def load_error() -> str | None:
    _load()
    return _load_err


def ensure_data() -> bool:
    """Kelime verisini hazırlar. Paket sitesindeki resmi indirme
    adresi ölü olabilir; önce mevcut pickle'ları dener, yoksa
    download() dener."""
    if not _load():
        return False
    try:
        _tn.create_word_set()
        return True
    except Exception:  # noqa: BLE001
        pass
    try:
        _tn.download()
        _tn.create_word_set()
        return True
    except Exception as e:  # noqa: BLE001
        globals()["_load_err"] = f"veri indirilemedi: {e}"[:200]
        return False


def syllabify(text: str) -> list[str] | None:
    """Cümleyi hecelere böler: "merhaba" → ["mer", "ha", "ba"]."""
    if not _load():
        return None
    try:
        return _tn.syllabicate_sentence(text) or None
    except Exception:  # noqa: BLE001
        return None


def segment_words(text: str) -> list[str] | None:
    """Bitişik yazılmış Türkçe metni kelimelere ayırır.

    "bugünhavaçokgüzel" → ["bugün", "hava", "çok", "güzel"] benzeri.
    Veri seti yoksa None döner.
    """
    if not _load():
        return None
    try:
        res = _tn.correct_text_without_space(text)
    except Exception:  # noqa: BLE001
        return None
    if not res:
        return None
    if isinstance(res, str):
        return res.split()
    if isinstance(res, (list, tuple)):
        out: list[str] = []
        for item in res:
            out.extend(str(item).split())
        return out or None
    return None


def is_turkish(text: str) -> bool | None:
    """Metnin Türkçe olup olmadığını sezgisel kontrol eder."""
    if not _load():
        return None
    try:
        return bool(_tn.is_turkish(text))
    except Exception:  # noqa: BLE001
        return None


def status() -> dict:
    ok = _load()
    return {
        "turkishnlp": ok,
        "error": _load_err if not ok else None,
        "data_ready": bool(ok and getattr(_tn, "all_words", None)),
    }
