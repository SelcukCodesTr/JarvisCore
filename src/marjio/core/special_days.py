"""Özel gün takvimi — reminders.py'den ayrıldı (C13).

Resmi günler (sabit), hareketli resmi günler (kural tabanlı) ve
dini günler (tabuler İslami takvim — "civil" epoch; görünüşe göre
ayın doğuşuna ±1-2 gün sapabilir, "tahmini" etiketlenir) +
`takvim.custom_days` kullanıcı günleri (`ozel:<ad>` slug).

Saf hesaplama katmanı — dosya/süreç yan etkisi yok. `reminders.py`
bütün isimleri yeniden dışa aktarır; mevcut `from
marjio.core.reminders import special_days` çağrıları bozulmaz.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any


# ---------------------------------------------------------------------------
# Takvim: Gregoryen <-> Hicri (tabuler İslami takvim, "civil" epoch)
# ---------------------------------------------------------------------------

def _islamic_to_jd(y: int, m: int, d: int) -> int:
    """Hicri (y,m,d) -> Julian Day Number (tabuler takvim)."""
    return (d + math.ceil(29.5 * (m - 1)) + (y - 1) * 354
            + math.floor((3 + 11 * y) / 30) + 1948440 - 1)


def _jd_to_gregorian(jd: int) -> date:
    """JDN -> date (Fliegel-Van Flandern)."""
    l = jd + 68569
    n = (4 * l) // 146097
    l -= (146097 * n + 3) // 4
    i = (4000 * (l + 1)) // 1461001
    l -= (1461 * i) // 4 - 31
    j = (80 * l) // 2447
    day = l - (2447 * j) // 80
    l = j // 11
    month = j + 2 - 12 * l
    year = 100 * (n - 49) + i + l
    return date(year, month, day)


def _islamic_year_for(g: date) -> int:
    jd = _gregorian_to_jd(g)
    return int((jd - 1948440) / 354.367) + 1


def _gregorian_to_jd(d: date) -> int:
    a = (14 - d.month) // 12
    y = d.year + 4800 - a
    m = d.month + 12 * a - 3
    return (d.day + (153 * m + 2) // 5 + 365 * y + y // 4
            - y // 100 + y // 400 - 32045)


def _islamic_date(g: date) -> tuple[int, int, int]:
    """Gregoryen gün -> yaklaşık (hicri_yıl, ay, gün)."""
    jd = _gregorian_to_jd(g)
    # Tersine çevirme: yaklaşık yıldan başlayıp gün eşitliğine yaklaş.
    iy = _islamic_year_for(g)
    for cand in (iy - 1, iy, iy + 1):
        diff = jd - _islamic_to_jd(cand, 1, 1)
        if 0 <= diff < 355:
            # ay/gün bul
            m = 1
            while m <= 12 and _islamic_to_jd(cand, m, 1) <= jd:
                if _islamic_to_jd(cand, m + 1, 1) > jd if m < 12 else True:
                    break
                m += 1
            day = jd - _islamic_to_jd(cand, m, 1) + 1
            return cand, m, int(day)
    return iy, 1, 1


# Hicri ay numaraları: 1=Muharrem … 9=Ramazan 10=Şevval 11=Zilkade 12=Zilhicce
_ISLAMIC_EVENTS = [
    # (hicri_ay, hicri_gün, ad, kaç gün sürer)
    (12, 10, "Kurban Bayramı", 4),
    (10, 1, "Ramazan Bayramı", 3),
    (12, 9, "Arefe Günü", 1),
    (3, 12, "Mevlid Kandili", 1),
    (7, 27, "Berat Kandili", 1),
    (8, 15, "Kadir Gecesi", 1),
    (2, 27, "Regaib Kandili", 1),
    (1, 1, "Hicri Yılbaşı", 1),
    (1, 10, "Aşure Günü", 1),
    (7, 15, "Safer?", 0),  # yer tutucu — süzülür
]
_ISLAMIC_EVENTS = [e for e in _ISLAMIC_EVENTS if e[3] > 0]


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """Yılın n'inci `weekday`'lı (Pzt=0) günü."""
    d = date(year, month, 1)
    delta = (weekday - d.weekday()) % 7
    return d + timedelta(days=delta + 7 * (n - 1))


_CUSTOM_DAYS_FN = None


def set_custom_days_source(fn) -> None:
    """app.py ayar deposundan özel gün listesi sağlayıcısını bağlar."""
    global _CUSTOM_DAYS_FN
    _CUSTOM_DAYS_FN = fn


def _custom_entries(year: int) -> list[dict[str, Any]]:
    """Ayar deposundaki kullanıcı-tanımlı günleri bu yıla çevirir.

    Biçim: {"ad": "...", "tarih": "MM-DD" | "YYYY-MM-DD"}.
    """
    out: list[dict[str, Any]] = []
    if _CUSTOM_DAYS_FN is None:
        return out
    try:
        items = _CUSTOM_DAYS_FN() or []
    except Exception:
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        ad, tarih = str(it.get("ad") or "").strip(), str(
            it.get("tarih") or "").strip()
        if not ad or not tarih:
            continue
        try:
            parts = [int(x) for x in tarih.replace(".", "-").split("-")]
            if len(parts) == 3:
                y_, m_, d_ = parts
                if y_ != year:
                    continue
            elif len(parts) == 2:
                m_, d_ = parts
                y_ = year
            else:
                continue
            out.append({"date": date(y_, m_, d_), "name": ad, "kind": "ozel"})
        except (ValueError, TypeError):
            continue
    return out


def special_days(year: int) -> list[dict[str, Any]]:
    """Verilen Gregoryen yılın özel günlerini döndürür.

    Her öğe: {"date": date, "name": str, "kind": "resmi"|"dini"|"ozel"}
    Dini günler tabuler takvime göredir (tahmini).
    """
    out: list[dict[str, Any]] = []

    def add(y_, m_, d_, name, kind):
        try:
            out.append({"date": date(y_, m_, d_), "name": name, "kind": kind})
        except ValueError:
            pass

    # --- sabit resmi / genel günler ---
    fixed = [
        (1, 1, "Yılbaşı", "resmi"), (3, 8, "Dünya Kadınlar Günü", "ozel"),
        (4, 23, "Ulusal Egemenlik ve Çocuk Bayramı", "resmi"),
        (5, 1, "Emek ve Dayanışma Günü", "resmi"),
        (5, 19, "Atatürk'ü Anma, Gençlik ve Spor Bayramı", "resmi"),
        (7, 15, "Demokrasi ve Milli Birlik Günü", "resmi"),
        (8, 30, "Zafer Bayramı", "resmi"),
        (10, 29, "Cumhuriyet Bayramı", "resmi"),
        (11, 24, "Öğretmenler Günü", "resmi"),
    ]
    for m, d, name, kind in fixed:
        add(year, m, d, name, kind)

    # --- hareketli resmi günler ---
    add(year, 5, _nth_weekday(year, 5, 6, 2).day, "Anneler Günü", "resmi")
    add(year, 6, _nth_weekday(year, 6, 6, 3).day, "Babalar Günü", "resmi")

    # --- dini günler (tabuler hicri, yaklaşık) ---
    iy = _islamic_year_for(date(year, 7, 1))
    for cand_iy in (iy - 1, iy, iy + 1):
        for (am, ad, name, span) in _ISLAMIC_EVENTS:
            jd0 = _islamic_to_jd(cand_iy, am, ad)
            for k in range(span):
                g = _jd_to_gregorian(jd0 + k)
                if g.year == year:
                    suffix = f" ({k + 1}. gün)" if span > 1 else ""
                    out.append({"date": g, "name": f"{name}{suffix}",
                                "kind": "dini"})
    out.extend(_custom_entries(year))
    return sorted(out, key=lambda e: e["date"])


def special_names() -> list[str]:
    """Hatırlatıcı için kullanılabilir özel gün adları (kind:name)."""
    names = []
    for _, _, name, kind in _ISLAMIC_EVENTS:
        slug = name.lower().replace(" ", "_").replace("ı", "i")
        names.append(f"dini:{slug}")
    return names + [
        "resmi:yilbasi", "resmi:ulusal_egemenlik_ve_cocuk_bayrami",
        "resmi:emek_ve_dayanisma_gunu",
        "resmi:ataturku_anma_genclik_ve_spor_bayrami",
        "resmi:demokrasi_ve_milli_birlik_gunu",
        "resmi:zafer_bayrami", "resmi:cumhuriyet_bayrami",
        "resmi:ogretmenler_gunu",
        "resmi:anneler_gunu", "resmi:babalar_gunu",
    ]


_SPECIAL_LOOKUP: dict[str, str] | None = None


def _special_lookup() -> dict[str, str]:
    """'dini:ramazan_bayrami' -> 'Ramazan Bayramı' eşlemesi."""
    global _SPECIAL_LOOKUP
    if _SPECIAL_LOOKUP is not None:
        return _SPECIAL_LOOKUP
    lut: dict[str, str] = {}
    for _, _, name, _ in _ISLAMIC_EVENTS:
        slug = name.lower().replace(" ", "_").replace("ı", "i")
        lut[f"dini:{slug}"] = name
    lut.update({
        "resmi:yilbasi": "Yılbaşı",
        "resmi:ulusal_egemenlik_ve_cocuk_bayrami":
            "Ulusal Egemenlik ve Çocuk Bayramı",
        "resmi:emek_ve_dayanisma_gunu": "Emek ve Dayanışma Günü",
        "resmi:ataturku_anma_genclik_ve_spor_bayrami":
            "Atatürk'ü Anma, Gençlik ve Spor Bayramı",
        "resmi:demokrasi_ve_milli_birlik_gunu":
            "Demokrasi ve Milli Birlik Günü",
        "resmi:zafer_bayrami": "Zafer Bayramı",
        "resmi:cumhuriyet_bayrami": "Cumhuriyet Bayramı",
        "resmi:ogretmenler_gunu": "Öğretmenler Günü",
        "resmi:anneler_gunu": "Anneler Günü",
        "resmi:babalar_gunu": "Babalar Günü",
    })
    _SPECIAL_LOOKUP = lut
    return lut


def special_label(key: str) -> str:
    return _special_lookup().get(key, key)


SPECIAL_ALIASES = {
    "ramazan bayramı": "dini:ramazan_bayrami",
    "ramazan bayrami": "dini:ramazan_bayrami",
    "kurban bayramı": "dini:kurban_bayrami",
    "kurban bayrami": "dini:kurban_bayrami",
    "arefe": "dini:arefe_gunu",
    "arefe günü": "dini:arefe_gunu",
    "mevlid": "dini:mevlid_kandili",
    "mevlid kandili": "dini:mevlid_kandili",
    "berat": "dini:berat_kandili",
    "kadir": "dini:kadir_gecesi",
    "kadir gecesi": "dini:kadir_gecesi",
    "regail": "dini:regail_kandili",
    "regaib": "dini:regail_kandili",
    "regail kandili": "dini:regail_kandili",
    "regaib kandili": "dini:regail_kandili",
    "yılbaşı": "resmi:yilbasi",
    "yilbasi": "resmi:yilbasi",
    "cumhuriyet": "resmi:cumhuriyet_bayrami",
    "cumhuriyet bayramı": "resmi:cumhuriyet_bayrami",
    "23 nisan": "resmi:ulusal_egemenlik_ve_cocuk_bayrami",
    "ulusal egemenlik": "resmi:ulusal_egemenlik_ve_cocuk_bayrami",
    "19 mayıs": "resmi:ataturku_anma_genclik_ve_spor_bayrami",
    "30 ağustos": "resmi:zafer_bayrami",
    "15 temmuz": "resmi:demokrasi_ve_milli_birlik_gunu",
    "1 mayıs": "resmi:emek_ve_dayanisma_gunu",
    "anneler günü": "resmi:anneler_gunu",
    "babalar günü": "resmi:babalar_gunu",
    "öğretmenler günü": "resmi:ogretmenler_gunu",
    "ogretmenler gunu": "resmi:ogretmenler_gunu",
}


def norm_special(key: str) -> str | None:
    """Kullanıcı girdisini resmi özel-gün anahtarına çevirir."""
    k = str(key or "").strip().lower()
    if k in special_names():
        return k
    alias = SPECIAL_ALIASES.get(k)
    if alias:
        return alias
    # Kanonik listeye/alias'a girmeyen ama çözülebilir anahtarlar:
    # "ozel:<ad>" kullanıcı günleri ve kısmi katlamalı "tür:slug"
    # biçimleri. special_days kayıtlarıyla karşılaştırıp kanonik
    # "tür:slug" (tam katlama) döner — next_fire da aynı katlamayı
    # kullanır.
    try:
        want = _day_slug(k)
        today = date.today()
        for year in (today.year, today.year + 1):
            for e in special_days(year):
                base = e["name"].split(" (")[0]
                dslug = _day_slug(base)
                if want in (_day_slug(f"{e['kind']}:{dslug}"),
                            dslug, _day_slug(e["name"])):
                    return f"{e['kind']}:{dslug}"
    except Exception:  # noqa: BLE001
        pass
    return None


_TR_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def _day_slug(name: str) -> str:
    return name.lower().translate(_TR_FOLD).replace(" ", "_")


def next_special_date(special_key: str, after: date) -> date | None:
    """Özel gün anahtarının `after` tarihinden sonraki ilk tarihi."""
    lut = _special_lookup()
    target = lut.get(special_key)
    slug = None
    if target is None and special_key.startswith("ozel:"):
        slug = _day_slug(special_key[5:])
    if target is None and slug is None:
        return None
    for year in (after.year, after.year + 1, after.year + 2):
        for e in special_days(year):
            if slug is not None:
                hit = _day_slug(e["name"]) == slug or \
                    _day_slug(e["name"]).startswith(slug)
            else:
                hit = e["name"].startswith(target)
            if hit and e["date"] > after:
                return e["date"]
    return None
