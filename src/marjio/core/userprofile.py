"""Kullanıcı profili — sohbetlerden öğrenilen tercih/ilgi özeti.

Her kullanıcı mesajı ``observe()`` ile hafif istatistiklere işlenir:
konu anahtar kelimeleri (TF sayacı), açık tercihler ("unutma:",
"her zaman", "asla" kalıpları) ve etkileşim tarzı ipuçları.
``profile_context()`` bunları modele enjekte edilecek kısa bir
Türkçe özet olarak döndürür — Marjio kullanıcının ilgi alanlarını,
talep tiplerini ve üslubunu her sohbette bilir.

Tamamen opsiyoneldir: dosya yoksa/bozuksa boş profil döner, hiçbir
akışı bloklamaz. Veri ``data/user_profile.json`` altında tutulur.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

_FILE: Path | None = None
_cache: dict[str, Any] | None = None

# Kaynak: app DATA dizini — tembel çözülür (testlerde monkeypatch edilebilir)
def _path() -> Path:
    global _FILE
    if _FILE is None:
        try:
            from marjio.server import app as _srv  # noqa: PLC0415
            _FILE = _srv.DATA / "user_profile.json"
        except Exception:  # noqa: BLE001 — core bağımsız kullanıldığında
            _FILE = Path("data/user_profile.json")
    return _FILE


def _load() -> dict[str, Any]:
    global _cache
    if _cache is not None:
        return _cache
    try:
        _cache = json.loads(_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        _cache = {}
    _cache.setdefault("keywords", {})
    _cache.setdefault("facts", [])
    _cache.setdefault("style", {})
    _cache.setdefault("dow_kw", {})
    _cache.setdefault("messages", 0)
    _cache.setdefault("updated_at", 0)
    return _cache


def _save() -> None:
    try:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(_cache, ensure_ascii=False, indent=1),
                     encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


_WORD_RE = re.compile(r"[A-Za-zÇĞÖŞİÜçğıöşüâîûÂÎÛ]{4,}")
# Emoji aralığı — üslup istatistiği için basit eşleşme
_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF☀-➿\U0001F1E6-\U0001F1FF]")
_STOP = {
    "bana", "benim", "senin", "için", "gibi", "daha", "çok", "biraz",
    "şey", "olsun", "yani", "ama", "fakat", "çünkü", "nasıl", "neden",
    "ne", "mi", "mı", "mu", "mü", "ve", "ile", "de", "da", "ki", "bu",
    "şu", "o", "ben", "sen", "biz", "siz", "onlar", "her", "hiç",
    "olan", "olarak", "gibi", "kadar", "göre", "üzere", "sonra",
    "önce", "şimdi", "bugün", "yarın", "dün", "evet", "hayır", "tamam",
    "lütfen", "rica", "ederim", "teşekkür", "selam", "merhaba",
}

# Açık tercih kalıpları → fact kaydı
_FACT_RES = [
    (re.compile(r"(?:unutma|hatırla)[:\s,]+(.{10,200})", re.I), "note"),
    (re.compile(r"her\s+zaman\s+(.{10,160})", re.I), "always"),
    (re.compile(r"asla\s+(.{10,160})", re.I), "never"),
    (re.compile(r"tercihim[:\s]+(.{10,160})", re.I), "pref"),
    (re.compile(r"bana\s+göre[:\s]+(.{10,160})", re.I), "pref"),
    (re.compile(r"öyle\s+yap[:\s]+(.{10,160})", re.I), "pref"),
    (re.compile(r"böyle\s+yapma[:\s]+(.{10,160})", re.I), "avoid"),
]

_STYLE_RES = {
    "kisa": re.compile(r"kısa\s+(?:cevap|yanıt|tut)|özet\s+geç|detay\s+isteme",
                       re.I),
    "uzun": re.compile(r"detaylı\s+(?:anlat|açıkla)|uzun\s+anlat",
                       re.I),
    "teknik": re.compile(r"teknik\s+detay|kod\s+örneği|implementasyon",
                         re.I),
    "sade": re.compile(r"sade\s+(?:anlat|dil)|basitçe\s+anlat", re.I),
}


def observe(text: str, ts: float | None = None) -> None:
    """Kullanıcı mesajını profil istatistiklerine işler (ucuz, senkron)."""
    t = (text or "").strip()
    if len(t) < 8:
        return
    p = _load()
    p["messages"] = int(p.get("messages") or 0) + 1
    _ts = float(ts) if ts else time.time()
    p["updated_at"] = int(_ts)

    # Konu anahtarları — Türkçe küçük harfe indirgenmiş kelime frekansı
    low = t.lower()
    words = [w for w in _WORD_RE.findall(low)
             if w not in _STOP and not w.isdigit()]
    kws = p["keywords"]
    for w in words:
        kws[w] = int(kws.get(w, 0)) + 1
    # Sözlük şişmesin — en sık 400 kelimeyi tut
    if len(kws) > 600:
        keep = sorted(kws.items(), key=lambda kv: -kv[1])[:400]
        p["keywords"] = dict(keep)

    # Zaman serisi — ISO hafta kovaları (son 8 hafta); haftalık
    # rapordaki "bu hafta X'e daha çok zaman ayırdın" trendi için.
    wk = p.setdefault("wk_kw", {})
    wkey = time.strftime("%G-W%V", time.localtime(_ts))
    bucket = wk.setdefault(wkey, {})
    for w in set(words):
        bucket[w] = int(bucket.get(w, 0)) + 1
    if len(bucket) > 300:
        keep = sorted(bucket.items(), key=lambda kv: -kv[1])[:200]
        wk[wkey] = dict(keep)
    if len(wk) > 8:   # en eski haftaları at
        for old in sorted(wk)[:-8]:
            wk.pop(old, None)

    # Açık tercihler → kalıcı fact (tekrarları önle, 60 ile sınırla)
    facts = p["facts"]
    for rx, kind in _FACT_RES:
        m = rx.search(t)
        if m:
            fact = {"kind": kind, "text": m.group(1).strip()[:200],
                    "ts": int(_ts)}
            if fact["text"] not in {f.get("text") for f in facts}:
                facts.append(fact)
    if len(facts) > 60:
        p["facts"] = facts[-60:]

    # Üslup ipuçları — sayım olarak biriktir
    style = p["style"]
    for k, rx in _STYLE_RES.items():
        if rx.search(t):
            style[k] = int(style.get(k, 0)) + 1

    # Üslup İkizliği v1 — mesaj başına ortalama uzunluk/emoji/soru
    # sayaçları; style_directive() bunlardan üslup komutu üretir.
    style["_len_sum"] = int(style.get("_len_sum") or 0) + len(t)
    style["_emoji_sum"] = int(style.get("_emoji_sum") or 0) + \
        len(_EMOJI_RE.findall(t))
    style["_q_sum"] = int(style.get("_q_sum") or 0) + t.count("?")

    # Günlük tekrarlar — aynı hafta gününde tekrar eden konular
    # "rutin" olarak öğrenilir ("her pazartesi docker konuşuyoruz")
    dow = str(time.localtime(_ts).tm_wday)
    slot = p["dow_kw"].setdefault(dow, {})
    for w in set(_WORD_RE.findall(low)):
        if w in _STOP or w.isdigit():
            continue
        slot[w] = int(slot.get(w, 0)) + 1
    if len(slot) > 300:
        keep = sorted(slot.items(), key=lambda kv: -kv[1])[:200]
        p["dow_kw"][dow] = dict(keep)

    _save()


_DAYS_TR = ["Pazartesi", "Salı", "Çarşamba", "Perşembe",
            "Cuma", "Cumartesi", "Pazar"]


def top_keywords(n: int = 8) -> list[tuple[str, int]]:
    """En sık anahtar kelimeler — haftalık özet gibi raporlar için."""
    p = _load()
    return sorted((p.get("keywords") or {}).items(),
                  key=lambda kv: -kv[1])[:n]


def routines(min_count: int = 3, top: int = 3) -> list[str]:
    """Günlük tekrar eden konular — 'rutin' listesi.

    Aynı hafta gününde ``min_count``+ kez görülen anahtar kelimeler
    rutin sayılır; profile_context'e ve status'e beslenir."""
    p = _load()
    out: list[str] = []
    for dow, slot in sorted((p.get("dow_kw") or {}).items()):
        try:
            day = _DAYS_TR[int(dow)]
        except (ValueError, IndexError):
            continue
        cands = sorted(((w, c) for w, c in (slot or {}).items()
                        if int(c or 0) >= min_count),
                       key=lambda kv: -kv[1])[:top]
        if cands:
            out.append(day + ": " + ", ".join(
                f"{w}({c})" for w, c in cands))
    return out


def profile_context(limit_facts: int = 8) -> str:
    """Modele enjekte edilecek kısa profil özeti (Türkçe)."""
    p = _load()
    if not p.get("messages"):
        return ""
    parts: list[str] = []
    top = sorted((p.get("keywords") or {}).items(),
                 key=lambda kv: -kv[1])[:12]
    if top:
        parts.append("Yoğun konular: " + ", ".join(
            f"{w}({c})" for w, c in top))
    style = p.get("style") or {}
    if style:
        st = sorted(style.items(), key=lambda kv: -kv[1])
        parts.append("Üslup eğilimleri: " + ", ".join(
            f"{k}({c})" for k, c in st[:4]))
    facts = (p.get("facts") or [])[-limit_facts:]
    if facts:
        lines = []
        for f in facts:
            tag = {"always": "her zaman", "never": "asla",
                   "pref": "tercih", "avoid": "kaçınma",
                   "note": "not"}.get(f.get("kind"), "not")
            lines.append(f"- [{tag}] {f.get('text')}")
        parts.append("Kayıtlı tercihler:\n" + "\n".join(lines))
    ruts = routines()
    if ruts:
        parts.append("Rutin konular (haftanın belirli günlerinde "
                     "tekrar ediyor):\n" + "\n".join(ruts[:5]))
    if not parts:
        return ""
    return ("[Kullanıcı profili — önceki sohbetlerden öğrenilen]\n"
            + "\n".join(parts))


def style_directive() -> str:
    """Üslup İkizliği — profil istatistiklerinden modele gidecek
    kısa üslup komutu. Yeterli veri yoksa boş döner; abartıdan
    kaçınmak için en fazla 2 ipucu verir."""
    p = _load()
    msgs = int(p.get("messages") or 0)
    if msgs < 10:
        return ""
    style = p.get("style") or {}
    n = max(msgs, 1)
    avg_len = int(style.get("_len_sum") or 0) / n
    emoji_per = int(style.get("_emoji_sum") or 0) / n
    q_per = int(style.get("_q_sum") or 0) / n
    hints: list[str] = []
    # Açık tercihler baskınsa onlar kazanır
    votes = {k: int(style.get(k) or 0) for k in ("kisa", "uzun",
                                               "teknik", "sade")}
    top_vote = max(votes.items(), key=lambda kv: kv[1])
    if top_vote[1] >= 5 and top_vote[1] >= sum(votes.values()) * 0.4:
        hints.append({"kisa": "kısa ve özlü",
                      "uzun": "detaylı anlatımlı",
                      "teknik": "teknik derinlikli",
                      "sade": "sade dilli"}[top_vote[0]])
    elif avg_len < 60:
        hints.append("kısa ve özlü")
    elif avg_len > 280:
        hints.append("detaylı")
    if emoji_per > 0.25:
        hints.append("emoji dostu")
    if not hints:
        return ""
    return ("[Üslup ipucu — kullanıcının yazım tarzına hafifçe uy: "
            + ", ".join(hints[:2]) + "]")


def weekly_trend(top: int = 3) -> list[tuple[str, int, int]]:
    """Bu hafta vs geçen hafta en çok artan konular.

    Döner: [(kelime, bu_hafta_sayısı, geçen_hafta_sayısı), ...]
    yalnızca bu haftada belirgin olanlar (geçen hafta ~0 dahil)."""
    p = _load()
    wk = p.get("wk_kw") or {}
    if len(wk) < 2:
        return []
    keys = sorted(wk)
    this_w, prev_w = keys[-1], keys[-2]
    cur, prev = wk[this_w] or {}, wk[prev_w] or {}
    out = []
    for w, c in sorted(cur.items(), key=lambda kv: -kv[1]):
        pc = int(prev.get(w) or 0)
        if c >= 3 and c > pc * 1.5:
            out.append((w, int(c), pc))
        if len(out) >= top:
            break
    return out


def status() -> dict:
    p = _load()
    style = p.get("style") or {}
    n = max(int(p.get("messages") or 0), 1)
    return {
        "messages": int(p.get("messages") or 0),
        "keywords": len(p.get("keywords") or {}),
        "top_keywords": sorted((p.get("keywords") or {}).items(),
                               key=lambda kv: -kv[1])[:10],
        "facts": len(p.get("facts") or []),
        "routines": routines(),
        # üslup özeti — sayaçlar "_" önekli iç alanları dışarı vermez
        "style_votes": {k: int(v) for k, v in style.items()
                        if not k.startswith("_")},
        "style_avg": {
            "len": round(int(style.get("_len_sum") or 0) / n),
            "emoji": round(int(style.get("_emoji_sum") or 0) / n, 1),
            "questions": round(int(style.get("_q_sum") or 0) / n, 1)},
        "updated_at": int(p.get("updated_at") or 0),
        "context_chars": len(profile_context()),
    }


def reset() -> None:
    global _cache
    _cache = None
    try:
        _path().unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
