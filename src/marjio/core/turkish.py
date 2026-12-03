"""Turkce yazim denetimi — frekans sozlukluSuggestion.

Sozluk: src/marjio/data/tr_50k.txt (hermitdave/FrequencyWords
tr_50k, sira = frekans sirasi) + data/turkish_dict.json starter sozluk
(agirlikli, Marjio domain kelimeleri). Eslesme icin iki taraf da
ASCII'ye katlanir (fold); oneriler sozlukteki asil Turkce yazimla doner.
"""
from __future__ import annotations

import json
import re
from difflib import get_close_matches
from pathlib import Path
from typing import Any

_PKG_DATA = (Path(__file__).resolve().parents[1]
             / "data" / "tr_50k.txt")
_REPO_DATA = (Path(__file__).resolve().parents[3]
              / "data" / "tr_50k.txt")
_DICT_FILE = _PKG_DATA if _PKG_DATA.exists() else _REPO_DATA
# Önce repo data/ (kullanıcının genişletebildiği canlı sözlük),
# yoksa paketle gelen starter — temiz checkout'ta da çalışır.
_STARTER_REPO = (Path(__file__).resolve().parents[3]
                 / "data" / "turkish_dict.json")
_STARTER_PKG = (Path(__file__).resolve().parents[1]
                / "data" / "turkish_dict.json")
_STARTER_FILE = (_STARTER_REPO if _STARTER_REPO.exists()
                 else _STARTER_PKG)
_WORD_RE = re.compile(r"[A-Za-zÇĞÖŞİÜçğıöşüâîûÂÎÛ']+")
_SKIP = {"api", "url", "id", "cpu", "gpu", "ai", "hdd", "ssd", "usb",
         "pdf", "json", "html", "css", "sql", "ios", "ok", "vs"}

_FOLD = str.maketrans({
    "ç": "c", "Ç": "c", "ğ": "g", "Ğ": "g", "ı": "i", "I": "i",
    "İ": "i", "ö": "o", "Ö": "o", "ş": "s", "Ş": "s", "ü": "u",
    "Ü": "u", "â": "a", "Â": "a", "î": "i", "Î": "i", "û": "u",
    "Û": "u",
})

# fold -> (gorunen_yazi, sira)  — dosya frekans sirali oldugundan
# ayni fold'da ilk (en sik) yazim kazanir.
_INDEX: dict[str, tuple[str, int]] | None = None
_KEYS: list[str] | None = None


def _tr_lower(s: str) -> str:
    out = []
    for ch in s:
        if ch == "İ":
            out.append("i")
        elif ch == "I":
            out.append("ı")
        else:
            out.append(ch.lower())
    return "".join(out)


def _tr_upper_first(s: str) -> str:
    if not s:
        return s
    ch = s[0]
    up = {"i": "İ", "ı": "I"}.get(ch, ch.upper())
    return up + s[1:]


def fold(word: str) -> str:
    return _tr_lower(word).translate(_FOLD)


def _load() -> dict[str, tuple[str, int]]:
    global _INDEX, _KEYS
    if _INDEX is None:
        idx: dict[str, tuple[str, int]] = {}
        try:
            lines = _DICT_FILE.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        rank = 0
        for ln in lines:
            parts = ln.split()
            if not parts:
                continue
            w = parts[0].strip(".,!?;:\"'")
            if len(fold(w)) < 2:
                continue
            rank += 1
            f = fold(w)
            if f not in idx:
                idx[f] = (_tr_lower(w), rank)
        # Starter sozluk: data/turkish_dict.json (agirlik = frekans).
        # tr_50k'da bulunmayan domain kelimelerini de ekler; agirlikli
        # kelimeler daha dusuk rank (daha sik) alir.
        try:
            starter = json.loads(_STARTER_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            starter = {}
        for raw, weight in (starter.get("words") or {}).items():
            w = str(raw).strip()
            f = fold(w)
            if len(f) < 2 or f in _SKIP:
                continue
            try:
                s_rank = max(1, 2000 - int(weight) * 150)
            except (TypeError, ValueError):
                s_rank = 2000
            prev = idx.get(f)
            if prev is None or s_rank < prev[1]:
                idx[f] = (_tr_lower(w), s_rank)
        _INDEX = idx
        _KEYS = list(idx)
    return _INDEX


def _lev(a: str, b: str) -> int:
    """Levenshtein mesafesi (kisa kelimeler icin yeterli)."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _freq_bonus(rank: int) -> float:
    return 0.08 / (1.0 + rank / 3000.0)


def _ranked(f: str, n: int = 30) -> list[tuple[str, float, int, float]]:
    """(fold, benzerlik, sira, toplam_skor) — once difflib adaylari,
    sonra Levenshtein + frekans ile yeniden siralama."""
    idx = _load()
    cand = get_close_matches(f, _KEYS or [], n=n, cutoff=0.55)
    scored = []
    for k in cand:
        dist = _lev(f, k)
        sim = 1.0 - dist / max(len(f), len(k))
        _disp, rank = idx[k]
        scored.append((k, sim, rank, sim + _freq_bonus(rank)))
    scored.sort(key=lambda x: (-x[3], x[2]))
    return scored


def suggestions(word: str, limit: int = 5,
                min_sim: float = 0.72) -> list[str]:
    """Yazim adaylari — benzerlik+frekans karisik, Turkce yazimla."""
    idx = _load()
    f = fold(word.strip(".,!?;:\"'"))
    if len(f) < 3 or f in _SKIP or f in idx:
        return []
    out = []
    seen = set()
    for k, sim, _rank, _total in _ranked(f):
        if sim < min_sim:
            break
        disp = idx[k][0]
        if disp not in seen:
            seen.add(disp)
            out.append(disp)
        if len(out) >= limit:
            break
    return out


def _best(word: str) -> str | None:
    f = fold(word.strip(".,!?;:\"'"))
    if len(f) < 4 or f in _SKIP:
        return None
    idx = _load()
    if f in idx:
        return None
    ranked = _ranked(f, n=8)
    if not ranked:
        return None
    k, sim, _rank, _total = ranked[0]
    if sim < 0.80:
        return None
    return idx[k][0]


def _split_or_none(orig: str) -> str | None:
    """Sözlükte olmayan uzun bitişik yazıyı kelimelere böler.

    turkishnlp'nin correct_text_without_space'i kullanır; bölünen
    her parça sözlükteyse "kelime1 kelime2" döner, aksi halde None.
    """
    f = fold(orig)
    if len(f) < 6:
        return None
    try:
        from marjio.core import turkish_nlp  # noqa: PLC0415
        parts = turkish_nlp.segment_words(orig)
    except Exception:  # noqa: BLE001
        return None
    if not parts or len(parts) < 2:
        return None
    idx = _load()
    words = []
    for p in parts:
        fp = fold(str(p).strip(".,!?;:\"'"))
        if not fp or fp not in idx:
            return None
        words.append(_tr_lower(str(p)))
    return " ".join(words)


def correct(text: str) -> str:
    """Yalnizca yuksek-guven benzerliginde kelime degistirir.

    Turkce eklemeli oldugundan agresif duzeltme tehlikelidir;
    esik 0.80 + min 4 harf. Ozgun buyuk harf korunur.
    Sözlükte olmayan uzun bitişik yazılar önce kelimelere ayrılmayı
    dener (turkishnlp), olmazsa benzerlik düzeltmesine düşer.
    """
    def sub(m: re.Match) -> str:
        orig = m.group(0)
        split = _split_or_none(orig)
        if split:
            return split
        best = _best(orig)
        if not best:
            return orig
        if orig[:1].isupper():
            best = _tr_upper_first(best)
        return best

    return _WORD_RE.sub(sub, text)


def analyze(text: str) -> dict[str, Any]:
    """Bilinmeyen kelimeleri + onerileri raporlar (degistirmez)."""
    idx = _load()
    lang = None
    try:
        from marjio.core import turkish_nlp  # noqa: PLC0415
        lang = turkish_nlp.is_turkish(text)
    except Exception:  # noqa: BLE001
        pass
    errs = []
    for m in _WORD_RE.finditer(text):
        orig = m.group(0)
        f = fold(orig)
        if len(f) < 3 or f in _SKIP or orig.isupper():
            continue
        if f in idx:
            continue
        sug = suggestions(orig, limit=3)
        if sug:
            errs.append({"word": orig, "suggestions": sug})
    return {"errors": errs, "ok": not errs,
            "dict_size": len(idx), "is_turkish": lang}
