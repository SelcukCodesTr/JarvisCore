"""Secret maskeleme — journal, tool çıktıları ve model bağlamında
API anahtarı/token/şifre kalıplarını `***` ile değiştirir.

Choke point'ler: Journal.append (kalıcı kayıt) ve araç sonucu
biçimlendirme (modele/user'a giden metin). Dosya içerikleri okunurken
kasıtlı secret'lar da maskelenir — yanlış pozitif riski kabul
edilebilir (güvenlik > nadir kullanım rahatsızlığı).
"""

from __future__ import annotations

import re
from typing import Any

_PATTERNS: list[tuple[re.Pattern, str]] = [
    # Genel "key=value" sırları — değer en az 6 karakter
    (re.compile(r"(?i)\b(api[_-]?key|apikey|secret|token|password|passwd|"
                r"pwd|access[_-]?key|private[_-]?key|client[_-]?secret)"
                r"(\s*[:=]\s*[\"']?)([^\s\"'&,;}]{6,})"),
     r"\1\2***"),
    # Bilinen token önekleri
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), "sk-***"),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}"), "ghp_***"),
    (re.compile(r"\bgho_[A-Za-z0-9]{20,}"), "gho_***"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), "github_pat_***"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AKIA***"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"), "xox-***"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{12,}"), "Bearer ***"),
    # URL içi kullanıcı:şifre
    (re.compile(r"(https?://[^:\s/]+:)([^@\s/]{3,})(@)"), r"\1***\3"),
    # PEM özel anahtar blokları
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?"
                r"-----END [A-Z ]*PRIVATE KEY-----"),
     "-----BEGIN *** PRIVATE KEY----- ***"),
]


def mask(text: str) -> str:
    """Metindeki bilinen secret kalıplarını maskeler."""
    if not text:
        return text
    for pat, rep in _PATTERNS:
        text = pat.sub(rep, text)
    return text


def mask_obj(obj: Any) -> Any:
    """dict/list içindeki tüm string'leri recursive maskeler."""
    if isinstance(obj, str):
        return mask(obj)
    if isinstance(obj, dict):
        return {k: mask_obj(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [mask_obj(v) for v in obj]
    return obj
