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


# --- Semantik niyet yedeği -----------------------------------------
# Regex kuralları bilinen kalıpları yakalar; görülmemiş Türkçe
# kalıplar için bge-m3 embedding benzerliği (stall_detect deseni).
# Her araç için 3-4 prototip cümle — max-pool cosine, eşik+margin.

_TOOL_PROTOS: dict[str, list[str]] = {
    "list_dir": [
        "klasörün içeriğini listele", "dizindeki dosyaları göster",
        "bu klasörde neler var", "içerikleri listele", "dosyaları say",
    ],
    "read_file": [
        "dosyayı oku", "içeriğini göster", "bir bak", "içeriği oku",
        "dosyanın metnini ver", "bir göz at", "içeriğine bak",
        "metnine bak", "içeriğini bir oku",
    ],
    "write_file": [
        "dosya oluştur ve içine yaz", "yeni dosya yaz", "içeriği kaydet",
        "dosyaya metin ekle", "oluştur ve yaz",
    ],
    "create_dir": [
        "klasör oluştur", "dizin aç", "yeni klasör yap", "klasör kur",
    ],
    "delete_path": [
        "dosyayı sil", "klasörü sil", "sil gitsin", "kalıcı olarak sil",
        "çöp kutusuna at",
    ],
    "run_command": [
        "komut çalıştır", "terminalde çalıştır", "scripti koştur",
        "testleri çalıştır", "build al",
    ],
    "search_files": [
        "içinde X geçen dosyaları bul", "içerik ara", "hangi dosyada",
        "dosyalarda ara",
    ],
}

_proto_vecs: dict[str, list[list[float]]] | None = None
_MIN_SCORE = 0.40
_MIN_MARGIN = 0.02


def _cosine(a: list[float], b: list[float]) -> float:
    dot = na = nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    return dot / (na ** 0.5 * nb ** 0.5) if na and nb else 0.0


def _embed_batch(texts: list[str]) -> list[list[float]] | None:
    try:
        from marjio.core import embeddings  # noqa: PLC0415
        return embeddings.embedder.embed(list(texts))
    except Exception:  # noqa: BLE001
        return None


def semantic_tool(text: str) -> str | None:
    """Metne en yakın araç adını döner (yoksa/belirsizse None).

    bge-m3 embedder hazır değilse None — çağıran None'ı 'kural
    eşleşmedi' sayar. Skor ≥0.40 ve margin ≥0.03 şart."""
    global _proto_vecs
    t = (text or "").strip()
    if not t:
        return None
    try:
        from marjio.core.stall_detect import _embedder_ready  # noqa: PLC0415
        if not _embedder_ready():
            return None
    except Exception:  # noqa: BLE001
        return None
    if _proto_vecs is None:
        flat = [p for ps in _TOOL_PROTOS.values() for p in ps]
        vecs = _embed_batch(flat)
        if not vecs or len(vecs) != len(flat):
            return None
        _proto_vecs = {}
        i = 0
        for tool, ps in _TOOL_PROTOS.items():
            _proto_vecs[tool] = vecs[i:i + len(ps)]
            i += len(ps)
    v = _embed_batch([t[:2000]])
    if not v:
        return None
    q = v[0]
    ranked = sorted(
        ((max(_cosine(q, p) for p in ps), tool)
         for tool, ps in _proto_vecs.items()),
        reverse=True)
    (s1, t1), (s2, _t2) = ranked[0], ranked[1]
    if s1 >= _MIN_SCORE and (s1 - s2) >= _MIN_MARGIN:
        return t1
    return None
