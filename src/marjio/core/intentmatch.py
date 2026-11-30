"""Fiil-lemma eşleştirici — kural niyet katmanının morfolojik
katmanı (zeyrek + NLTK punkt_tab).

Neden: düz substring/regex eşleşmesi "köKÜNde"→"oku" gibi
kelime-içi çakışmaları yakalıyordu; ek farkındalığı olmadan
"okuyorum/okur/okuma" çekimlerini de güvenle ayırt edemiyorduk.
zeyrek (Zemberek'in MIT lisanslı saf-Python lemmatizer portu)
her token'ın lemma adaylarını verir; "okumak"→oku,
"silmek"→sil, "indirmek"→indir.

Kullanım: ``verb_in(text, {"oku", "ac"})`` — metindeki HERHANGİ
bir token lemma-kökü kümeye girerse True. Lemmatizer
kullanılamıyorsa None döner → çağıran regex fallback'e düşer.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

_analyzer: Any = None
_tried = False

# lemma son eki: -mAk/-mEk mastar eki (folded metinde 'mak/mek')
_LEMMA_SUFFIX_RE = re.compile(r"(?:mak|mek|ma|me)$", re.I)
_TOKEN_RE = re.compile(r"[\wçğıöşüâîûÇĞİÖŞÜ]+", re.UNICODE)


def _load():
    global _analyzer, _tried
    if _tried:
        return _analyzer is not None
    _tried = True
    try:
        import zeyrek  # noqa: PLC0415
        _analyzer = zeyrek.MorphAnalyzer()
        # lemmatize() ilk çağrıda NLTK punkt_tab ister — yoksa bir
        # kez indir (kurulum sonrası ortamda hazır olur).
        try:
            import nltk  # noqa: PLC0415
            nltk.download("punkt_tab", quiet=True)
        except Exception:  # noqa: BLE001
            pass
        return True
    except Exception:  # noqa: BLE001 — opsiyonel bağımlılık
        _analyzer = None
        return False


def available() -> bool:
    return _load()


@lru_cache(maxsize=4096)
def _lemmas(token: str) -> tuple[str, ...]:
    """Token'ın lemma adayları (folded, küçük harf, mastar eki
    soyulmuş). Analiz edilemezse token'ın kendisi döner — substring
    güvenli değil ama fallback davranışı korur."""
    if not _load() or not token:
        return ()
    try:
        out: list[str] = []
        for lem in _analyzer.lemmatize(token) or []:
            s = str(lem).strip().lower()
            s = _LEMMA_SUFFIX_RE.sub("", s)
            if s:
                out.append(s)
        return tuple(dict.fromkeys(out)) or (token.lower(),)
    except Exception:  # noqa: BLE001
        return (token.lower(),)


def verb_in(text: str, verbs: set[str]) -> bool | None:
    """Metinde lemma'sı `verbs` kümesinde olan fiil var mı?

    ``verbs`` folded küçük harf köklerdir ("oku", "yaz", "olustur").
    Lemmatizer yoksa None — çağıran regex fallback kullanmalı.
    """
    if not verbs:
        return False
    if not _load():
        return None
    low = (text or "").lower()
    for tok in _TOKEN_RE.findall(low):
        if len(tok) < 2:
            continue
        for lem in _lemmas(tok):
            if lem in verbs:
                return True
            # lemma 'olusturmak' gibi mastarsız gelebilir — kök
            # eşleşmesi için fiil tarafında da aynı normalizasyon
            if _LEMMA_SUFFIX_RE.sub("", lem) in verbs:
                return True
    return False


def verb_stem(verb: str) -> str:
    """Kural fiilini lemma-kök formuna çevirir ('oku'→'oku',
    'göster'→'goster')."""
    from marjio.core.orc_claims import _fold  # noqa: PLC0415
    return _LEMMA_SUFFIX_RE.sub("", _fold(verb).strip().lower())
