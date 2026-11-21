"""Planlayıcı (orkestra şefi) — çok adımlı istekleri alt adımlara böler.

Saf metin katmanı: cümleyi adım listesine çevirir, çalıştırmaz.
Yürütme app.py'de _dispatch_intent üzerinden yapılır — politika,
onay ve journal akışı her adımda aynen korunur.

Bölme kuralları:
1. Satır listeleri ("- ", "* ", "1. ", "• ") → her satır bir adım
2. Sıralı bağlaçlar: "önce/sonra/ardından/daha sonra/en son/son olarak"
3. ";" veya " ve " yalnızca plan işareti varken (liste/bağlaç varsa)
"""

from __future__ import annotations

import re

# Satır başı madde işaretleri
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")

# Sıralı bağlaçlar — cümleyi bölen gerçek "adım" işaretleri
_SEQ = re.compile(
    r"(?:^|\s)(?:önce|sonra|ardından|ardindan|daha\s+sonra|en\s+son|"
    r"son\s+olarak|bunun\s+ardından|peşinden|pesinden)\s+",
    re.IGNORECASE)

_FILLER = re.compile(
    r"(?i)\b(lütfen|lutfen|bana|biçimde|bicimde|şunu|sunu|onu|da|de|"
    r"ki|ile|için|icin|gibi|olan|olarak)\b")


def _clean(step: str) -> str:
    s = step.strip(" \t\n;,.")
    return s[:400]


def split_steps(text: str) -> list[str]:
    """Çok adımlı isteği adım cümlelerine böler.

    Tek adım dönerse plan değil demektir — çağıran normal akışa
    düşebilir.
    """
    text = (text or "").strip()
    if not text:
        return []

    # 1) Satır listesi — en güvenilir biçim
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) >= 2 and all(_BULLET.match(l) for l in lines):
        return [_clean(_BULLET.sub("", l)) for l in lines if _clean(_BULLET.sub("", l))]

    # 2) Sıralı bağlaçlarla böl
    parts = _SEQ.split(text)
    if len(parts) > 1:
        # ilk parça "önce X" ise "önce"yi at; bağlaçlar parçalar arasında
        # kaybolur — baştaki "önce"yi temizle
        steps = [_clean(p) for p in parts if _clean(p)]
        if steps and steps[0].lower().startswith(("önce ", "once ")):
            steps[0] = steps[0][5:].strip()
        return [s for s in steps if len(s) > 2]

    # 3) ";" ile ayrılmış ve her parça fiil taşıyorsa
    if ";" in text:
        parts = [p.strip() for p in text.split(";") if p.strip()]
        if len(parts) >= 2:
            return [_clean(p) for p in parts]

    return [_clean(text)]


def looks_like_plan(text: str) -> bool:
    """Metin gerçekten çok adımlı mı — otomatik tetikleme için."""
    return len(split_steps(text)) >= 2


def step_label(i: int, step: str) -> str:
    return f"Adım {i}: {step[:80]}"
