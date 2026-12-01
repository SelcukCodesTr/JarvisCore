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


def _mask_nested(text: str) -> str:
    """Tırnak ve parantez içeriğini boşluğa çevirir (aynı uzunlukta).

    "(örn. a, sonra, b)" gibi listelerdeki bağlaçlar adım sınırı
    değildir — desenler maskelenmiş metinde aranır, bölme orijinal
    metinde yapılır.
    """
    out = list(text)
    quote = None
    depth = 0
    for i, ch in enumerate(text):
        if quote:
            if ch != "\n":
                out[i] = " "
            if ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
            out[i] = " "
        elif ch in "([{":
            depth += 1
            out[i] = " "
        elif ch in ")]}":
            depth = max(0, depth - 1)
            out[i] = " "
        elif depth > 0:
            out[i] = " "
    return "".join(out)


def _top_level_parts(text: str, delim: str) -> list[str]:
    """`;` gibi ayraçları yalnızca tırnak/parantez dışında böler.

    "import json;json.load(...)" veya "(ağırlık; örn.)" içindeki
    noktalı virgüller adım sınırı DEĞİLDİR — komut/parantez içi
    kullanımlar korunur.
    """
    parts, buf = [], []
    quote = None
    depth = 0
    pairs = {")": "(", "]": "[", "}": "{"}
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
            buf.append(ch)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        if ch == delim and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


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

    # 2-3) Sıralı bağlaç / ";" bölme — YALNIZCA kısa metinlerde.
    # Uzun veryajlı talimatlarda "önce/sonra" bağlaçları plan değil
    # anlatımın parçasıdır ("sonra ROADMAP.md'ye yaz", "her
    # değişiklikten sonra doğrula") — bölmek her parçayı bağlamsız
    # ayrı bir run'a çevirip çalışmayı dağıtıyordu (2026-12 vaka:
    # 1.5k char'lık iki-aşamalı prompt 8 adıma parçalandı).
    # Açık plan biçimi (madde listesi) yukarıda zaten ele alındı;
    # uzun metinler tek parçık olarak ajana gider — ajan çok
    # adımlı işi kendi plan-first notuyla zaten yönetir.
    if len(text) > 700:
        return [_clean(text)]

    # 2) Sıralı bağlaçlarla böl — yalnızca tırnak/parantez DIŞINDAKİ
    # bağlaçlar sayılır (maskelenmiş metinde eşleşme aranır)
    masked = _mask_nested(text)
    seq_matches = list(_SEQ.finditer(masked))
    if seq_matches:
        parts = []
        prev = 0
        for m in seq_matches:
            parts.append(text[prev:m.start()])
            prev = m.end()
        parts.append(text[prev:])
        # ilk parça "önce X" ise "önce"yi at; bağlaçlar parçalar arasında
        # kaybolur — baştaki "önce"yi temizle
        steps = [_clean(p) for p in parts if _clean(p)]
        if steps and steps[0].lower().startswith(("önce ", "once ")):
            steps[0] = steps[0][5:].strip()
        return [s for s in steps if len(s) > 2]

    # 3) ";" ile ayrılmış ve her parça fiil taşıyorsa — yalnızca
    # tırnak/parantez DIŞINDAKİ ayraçlar sayılır
    if ";" in text:
        parts = [p.strip() for p in _top_level_parts(text, ";") if p.strip()]
        if len(parts) >= 2:
            return [_clean(p) for p in parts]

    return [_clean(text)]


def looks_like_plan(text: str) -> bool:
    """Metin gerçekten çok adımlı mı — otomatik tetikleme için."""
    return len(split_steps(text)) >= 2


def step_label(i: int, step: str) -> str:
    return f"Adım {i}: {step[:80]}"
