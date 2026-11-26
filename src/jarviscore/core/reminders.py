"""Hatırlatıcı / otomasyon planlayıcı + özel gün takvimi.

Kayıtlar JSON'da saklanır (data/reminders.json). Tetikleme app.py'deki
arka plan thread'i tarafından yapılır; ateşlenme journal + bildirim
akışına + Windows toast'a düşer.

Zamanlama türleri:
- once    : belirli tarih+saat (tek seferlik)
- daily   : her gün HH:MM
- weekly  : haftanın günleri [0-6] + HH:MM
- yearly  : her yıl month-day + HH:MM (doğum günü, yıl dönümü)
- special : dini/resmi/özel gün takviminden biri + HH:MM

Özel gün takvimi dini günleri İSLAMİ TAKVİM tabanlı takribi hesaplar
(görünüşe göre ayın doğuşuna ±1-2 gün sapabilir — "tahmini" olarak
etiketlenir). Resmi günler sabittir; hareketli resmi günler
(Anneler/Babalar Günü) kural tabanlı hesaplanır.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import threading
import time
import uuid
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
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
    return SPECIAL_ALIASES.get(k)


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


# ---------------------------------------------------------------------------
# Mağaza
# ---------------------------------------------------------------------------

_REMINDER_FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def _norm_reminder_text(text: str) -> str:
    """Hatırlatma metnini karşılaştırma için normalize eder (I4)."""
    return re.sub(r"\s+", " ", str(text).lower().translate(
        _REMINDER_FOLD)).strip()


def _schedule_key(schedule: dict | None) -> str:
    """Zamanlamanın kanonik anahtarı — sözlük anahtar sırası ve liste
    sırası (örn. days) aynı mantıksal zamanlamayı vermelidir (I4)."""
    def canon(value):
        if isinstance(value, dict):
            return {k: canon(value[k]) for k in sorted(value)}
        if isinstance(value, (list, tuple)):
            items = [canon(v) for v in value]
            try:
                return sorted(items, key=lambda x: json.dumps(
                    x, sort_keys=True, ensure_ascii=False, default=str))
            except TypeError:
                return items
        return value

    return json.dumps(canon(schedule or {}), sort_keys=True,
                      ensure_ascii=False, separators=(",", ":"))


class ReminderStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._clock_path = self.path.with_name(self.path.name + ".lock")
        if not self.path.exists():
            self._save({"reminders": [], "notifications": []})

    def _load(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {"reminders": [], "notifications": []}

    @contextlib.contextmanager
    def _file_lock(self, timeout: float = 10.0):
        """Süreçler arası kilit — birden çok backend aynı anda
        reminders.json'a yazarsa son-yazan-kazanır kaybı oluyordu
        (hatırlatma yeniden tetiklenmesi / silinen kayıtların dirilmesi).
        Windows'ta msvcrt.locking byte-range kilidi; POSIX'te no-op
        (ortam tek-process)."""
        if os.name != "nt":
            yield
            return
        import msvcrt
        f = open(self._clock_path, "a+b")
        try:
            if f.tell() == 0 and os.path.getsize(self._clock_path) == 0:
                f.write(b"0")
                f.flush()
            deadline = time.time() + timeout
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.time() > deadline:
                        raise TimeoutError(
                            "reminders.json kilidi alınamadı")
                    time.sleep(0.05)
            yield
        finally:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            f.close()

    @contextlib.contextmanager
    def _xlock(self):
        """Thread + dosya kilidi — tüm oku-değiştir-yaz bölümleri bunu
        kullanır; süreçler arası kayıp güncellemeyi önler."""
        with self._lock:
            with self._file_lock():
                yield

    def _save(self, data: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        # Windows'ta hedef dosya kısa süre açık kalırsa replace
        # WinError 32 verir — kısa retry ile aş.
        for attempt in range(5):
            try:
                tmp.replace(self.path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))

    # -- hatırlatıcılar -------------------------------------------------------

    def add(self, text: str, schedule: dict[str, Any], *,
            enabled: bool = True) -> dict[str, Any]:
        """schedule: {type: once|daily|weekly|yearly|special, time:"HH:MM",
        days?, month?, day?, date?, special?}"""
        text = " ".join(str(text).split())[:300]
        if not text:
            raise ValueError("Hatırlatma metni boş olamaz")
        with self._xlock():
            data = self._load()
            # I4 — aynı metin + aynı zamanlama zaten etkinse yeniden ekleme;
            # mevcut kaydı ``deduped: True`` ile döndür (API uyumluluğu için
            # dönüş şekli aynı: bir hatırlatma sözlüğü).
            norm = _norm_reminder_text(text)
            skey = _schedule_key(schedule)
            for existing in data.get("reminders", []):
                if (existing.get("enabled", True)
                        and _norm_reminder_text(
                            existing.get("text", "")) == norm
                        and _schedule_key(
                            existing.get("schedule")) == skey):
                    out = dict(existing)
                    out["deduped"] = True
                    return out
            entry = {"id": uuid.uuid4().hex[:10], "text": text,
                     "schedule": schedule, "enabled": enabled,
                     "created": time.time(), "last_fired": None}
            data["reminders"].append(entry)
            self._save(data)
        return entry

    def update(self, rid: str, *, text: str | None = None,
               schedule: dict | None = None,
               enabled: bool | None = None) -> dict | None:
        """Var olan hatırlatmanın metin/zamanlama/açık durumunu günceller."""
        with self._xlock():
            data = self._load()
            for r in data.get("reminders", []):
                if r.get("id") == rid:
                    if text is not None:
                        t = " ".join(str(text).split())[:300]
                        if not t:
                            raise ValueError("Hatırlatma metni boş olamaz")
                        r["text"] = t
                    if schedule is not None:
                        r["schedule"] = schedule
                    if enabled is not None:
                        r["enabled"] = bool(enabled)
                    self._save(data)
                    return r
        return None

    @staticmethod
    def _find_by_text(data: dict, text: str) -> dict | None:
        """Normalize edilmiş metinle hedef kaydı bulur (I4).

        Önce tam eşleşme, sonra kısmi eşleşme (kullanıcı metni kayıtlı
        metnin içinde ya da tersi) denenir.
        """
        norm = _norm_reminder_text(text)
        if not norm:
            return None
        rems = data.get("reminders", [])
        for r in rems:
            if _norm_reminder_text(r.get("text", "")) == norm:
                return r
        for r in rems:
            rnorm = _norm_reminder_text(r.get("text", ""))
            if rnorm and (norm in rnorm or rnorm in norm):
                return r
        return None

    def find_by_text(self, text: str) -> dict | None:
        """Metinle eşleşen hatırlatmayı döndürür (kopya)."""
        with self._xlock():
            r = self._find_by_text(self._load(), text)
            return dict(r) if r else None

    def update_by_text(self, text: str, *, new_text: str | None = None,
                       schedule: dict | None = None,
                       enabled: bool | None = None) -> dict | None:
        """Metinle hedef gösterilen hatırlatmayı günceller (I4).

        "X hatırlatmasını güncelle/değiştir" gibi isteklerde id gerekmez.
        """
        with self._xlock():
            data = self._load()
            r = self._find_by_text(data, text)
            if r is None:
                return None
            if new_text is not None:
                t = " ".join(str(new_text).split())[:300]
                if not t:
                    raise ValueError("Hatırlatma metni boş olamaz")
                r["text"] = t
            if schedule is not None:
                r["schedule"] = schedule
            if enabled is not None:
                r["enabled"] = bool(enabled)
            self._save(data)
            return dict(r)

    def cancel_by_text(self, text: str) -> dict | None:
        """Metinle hedef gösterilen hatırlatmayı kaldırır (I4).

        Kaldırılan kaydı döndürür; bulunamazsa None.
        """
        with self._xlock():
            data = self._load()
            r = self._find_by_text(data, text)
            if r is None:
                return None
            data["reminders"] = [x for x in data["reminders"]
                                 if x.get("id") != r.get("id")]
            self._save(data)
            return dict(r)

    def list(self, *, enabled_only: bool = False) -> list[dict]:
        data = self._load()
        out = data.get("reminders", [])
        if enabled_only:
            out = [r for r in out if r.get("enabled", True)]
        return sorted(out, key=lambda r: r.get("created", 0))

    def get(self, rid: str) -> dict | None:
        for r in self.list():
            if r["id"] == rid:
                return r
        return None

    def remove(self, rid: str) -> bool:
        with self._xlock():
            data = self._load()
            before = len(data["reminders"])
            data["reminders"] = [r for r in data["reminders"]
                                 if r["id"] != rid]
            if len(data["reminders"]) != before:
                self._save(data)
                return True
        return False

    def set_enabled(self, rid: str, enabled: bool) -> bool:
        with self._xlock():
            data = self._load()
            for r in data["reminders"]:
                if r["id"] == rid:
                    r["enabled"] = bool(enabled)
                    self._save(data)
                    return True
        return False

    # -- tetikleme ------------------------------------------------------------

    @staticmethod
    def _parse_hm(sched: dict) -> dtime:
        hm = str(sched.get("time") or "09:00")
        try:
            h, m = hm.split(":")[:2]
            return dtime(int(h), int(m))
        except (ValueError, AttributeError):
            return dtime(9, 0)

    def next_fire(self, rem: dict, after: datetime | None = None) -> datetime | None:
        """Bir sonraki tetiklenme anı (yerel zaman)."""
        sched = rem.get("schedule") or {}
        typ = sched.get("type", "daily")
        tm = self._parse_hm(sched)
        now = after or datetime.now()
        today = now.date()

        if typ == "once":
            try:
                dt = datetime.fromisoformat(str(sched.get("date", "")))
                dt = dt.replace(hour=tm.hour, minute=tm.minute,
                                second=0, microsecond=0)
                return dt if dt > now else None
            except ValueError:
                return None

        if typ in ("daily", "briefing"):
            cand = datetime.combine(today, tm)
            if cand <= now:
                cand += timedelta(days=1)
            return cand

        if typ == "weekly":
            days = sched.get("days") or []
            if not days:
                return None
            for i in range(8):
                d = today + timedelta(days=i)
                if d.weekday() in days:
                    cand = datetime.combine(d, tm)
                    if cand > now:
                        return cand
            return None

        if typ == "yearly":
            try:
                m, d = int(sched.get("month")), int(sched.get("day"))
            except (TypeError, ValueError):
                return None
            for y in (today.year, today.year + 1):
                try:
                    cand = datetime(y, m, d, tm.hour, tm.minute)
                except ValueError:
                    continue
                if cand > now:
                    return cand
            return None

        if typ == "special":
            key = sched.get("special") or ""
            for i in range(800):  # ~2 yıl ileriye bak
                d = today + timedelta(days=i)
                for e in special_days(d.year):
                    if e["date"] == d:
                        # ada göre eşle: key 'dini:ramazan_bayrami' veya
                        # resmi adın slug'ı
                        slug = (e["name"].split(" (")[0].lower()
                                .replace(" ", "_").replace("ı", "i"))
                        if key in (f"{e['kind']}:{slug}", slug, e["name"]):
                            cand = datetime.combine(d, tm)
                            if cand > now:
                                return cand
            return None
        return None

    def due(self, now: datetime | None = None,
            window_seconds: int = 1800) -> list[dict]:
        """Son `window_seconds` içinde zamanı gelip henüz ateşlenmemiş
        hatırlatıcılar. `last_fired` işareti çift tetiklemeyi önler;
        uygulama kapalıyken kaçan kayıtlar pencere dışıysa atlanır."""
        now = now or datetime.now()
        out = []
        for r in self.list(enabled_only=True):
            # son ~30 dk içinde planlanmış en yakın aday
            cand = self.next_fire(r, after=now - timedelta(
                seconds=window_seconds))
            if not cand or cand > now:
                continue
            last = r.get("last_fired")
            if last and last >= cand.timestamp():
                continue
            out.append(r)
        return out

    def mark_fired(self, rid: str) -> None:
        with self._xlock():
            data = self._load()
            for r in data["reminders"]:
                if r["id"] == rid:
                    r["last_fired"] = time.time()
            self._save(data)

    # -- bildirimler (uygulama içi akış) ---------------------------------------

    def notify(self, title: str, body: str, *, kind: str = "info",
               os_toast: bool = True) -> dict:
        with self._xlock():
            data = self._load()
            n = {"id": uuid.uuid4().hex[:10], "ts": time.time(),
                 "title": title[:200], "body": body[:800],
                 "kind": kind, "read": False}
            data.setdefault("notifications", []).append(n)
            data["notifications"] = data["notifications"][-300:]
            self._save(data)
        if os_toast:
            try:
                from jarviscore.core import notify as _n
                _n.toast(title, body, action_label="JarvisCore'u Aç")
            except Exception:
                pass   # toast hatası bildirimi asla düşürmez
        try:
            from jarviscore.core import events as _ev
            _ev.publish("notify", {"kind": kind, "title": title,
                                   "body": body})
        except Exception:
            pass
        return n

    def notifications(self, *, unread_only: bool = False,
                      limit: int = 100) -> list[dict]:
        data = self._load()
        ns = data.get("notifications", [])
        if unread_only:
            ns = [n for n in ns if not n.get("read")]
        return list(reversed(ns))[:limit]

    def mark_all_read(self) -> int:
        with self._xlock():
            data = self._load()
            n = 0
            for note in data.get("notifications", []):
                if not note.get("read"):
                    note["read"] = True
                    n += 1
            if n:
                self._save(data)
        return n

    def set_notification_read(self, nid: str, read: bool = True) -> bool:
        """Tek bildirimi okundu/okunmadı işaretler."""
        with self._xlock():
            data = self._load()
            for n in data.get("notifications", []):
                if n.get("id") == nid:
                    n["read"] = bool(read)
                    self._save(data)
                    return True
        return False

    def delete_notification(self, nid: str) -> bool:
        """Tek bildirimi akıştan siler."""
        with self._xlock():
            data = self._load()
            ns = data.get("notifications", [])
            kept = [n for n in ns if n.get("id") != nid]
            if len(kept) == len(ns):
                return False
            data["notifications"] = kept
            self._save(data)
        return True

    def clear_notifications(self, *, read_only: bool = False) -> int:
        """Bildirim akışını temizler — read_only=True ile yalnızca
        okunmuşlar silinir (okunmamışlar korunur)."""
        with self._xlock():
            data = self._load()
            ns = data.get("notifications", [])
            kept = [n for n in ns
                    if read_only and not n.get("read")]
            removed = len(ns) - len(kept)
            if removed:
                data["notifications"] = kept
                self._save(data)
        return removed
