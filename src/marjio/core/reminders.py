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
import os
import re
import threading
import time
import uuid
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any


# Takvim katmanı special_days.py'de — geriye uyumluluk için
# yeniden dışa aktarılır (C13).
from .special_days import (  # noqa: F401
    _islamic_to_jd,
    _jd_to_gregorian,
    _islamic_year_for,
    _gregorian_to_jd,
    _islamic_date,
    _nth_weekday,
    set_custom_days_source,
    _custom_entries,
    special_days,
    special_names,
    _special_lookup,
    special_label,
    norm_special,
    _day_slug,
    next_special_date,
    _TR_FOLD,
)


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


def _quiet_now(now: time.struct_time | None = None,
               spec: str | None = None) -> bool:
    """`ui.quiet_hours` 'SS:DD-SS:DD' aralığına göre sessiz mi?
    Geceyi aşan aralıklar (22:00-08:00) desteklenir; boş/geçersiz
    ayar → sessiz değil. settings.json'u doğrudan okur — core
    modülün server app'e bağımlılığı olmaz, ayar değişikliği anında
    görünür. `spec` verilirse dosya okunmaz (testler)."""
    if spec is None:
        try:
            p = (Path(__file__).resolve().parents[3] / "data"
                 / "settings.json")
            spec = str(json.loads(p.read_text(encoding="utf-8"))
                       .get("ui", {}).get("quiet_hours", "") or "").strip()
        except Exception:
            return False
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$",
                 spec)
    if not m:
        return False
    h1, m1, h2, m2 = (int(g) for g in m.groups())
    lt = now or time.localtime()
    cur, a, b = lt.tm_hour * 60 + lt.tm_min, h1 * 60 + m1, h2 * 60 + m2
    return a <= cur <= b if a <= b else (cur >= a or cur <= b)


def _ui_setting(key: str, default: Any = None) -> Any:
    """settings.json `ui` grubundan tek anahtar — core modülün
    server app'e bağımlılığı olmadan (dosya doğrudan okunur, anlık
    güncel)."""
    try:
        p = Path(__file__).resolve().parents[3] / "data" / "settings.json"
        return json.loads(p.read_text(encoding="utf-8")) \
            .get("ui", {}).get(key, default)
    except Exception:
        return default


def _muted_match(title: str, patterns: list) -> str | None:
    """Başlık susturulmuş kalıplardan biriyle eşleşiyor mu?
    Normalize edilmiş substring eşleşmesi (TR katlamalı)."""
    t = _norm_reminder_text(title)
    for pat in patterns or []:
        p = _norm_reminder_text(str(pat))
        if p and p in t:
            return str(pat)
    return None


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
            # _day_slug tam katlama (çğıöşü→cgiosu) — hem saklı anahtar
            # hem gün adı aynı dönüşümden geçer; aksi halde ş/ğ/ö/ü/ç
            # içeren gün adları (Yılbaşı, Öğretmenler Günü, özel
            # günler) hiç eşleşmezdi.
            kfold = _day_slug(key)
            for i in range(800):  # ~2 yıl ileriye bak
                d = today + timedelta(days=i)
                for e in special_days(d.year):
                    if e["date"] == d:
                        dslug = _day_slug(e["name"].split(" (")[0])
                        if (kfold in (f"{e['kind']}:{dslug}", dslug)
                                or key == e["name"]):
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
            muted_pat = _muted_match(title, data.get("muted"))
            n = {"id": uuid.uuid4().hex[:10], "ts": time.time(),
                 "title": title[:200], "body": body[:800],
                 "kind": kind, "read": False}
            if muted_pat:
                n["muted"] = muted_pat   # akışa yazılır, popup susar
            data.setdefault("notifications", []).append(n)
            data["notifications"] = data["notifications"][-300:]
            self._save(data)
        if os_toast and not muted_pat and kind != "approval" \
                and _quiet_now():
            os_toast = False   # sessiz saatler: akışa yazılır, toast susar
        if os_toast and not muted_pat:
            try:
                from marjio.core import notify as _n
                _n.toast(title, body, action_label="Marjio'u Aç")
            except Exception:
                pass   # toast hatası bildirimi asla düşürmez
        try:
            from marjio.core import events as _ev
            _ev.publish("notify", {"kind": kind, "title": title,
                                   "body": body,
                                   "muted": bool(muted_pat)})
        except Exception:
            pass
        return n

    def notifications(self, *, unread_only: bool = False,
                      limit: int = 100, q: str = "") -> list[dict]:
        self._auto_read_sweep()
        data = self._load()
        ns = data.get("notifications", [])
        if unread_only:
            ns = [n for n in ns if not n.get("read")]
        if q:
            nq = _norm_reminder_text(q)
            ns = [n for n in ns
                  if nq in _norm_reminder_text(
                      f"{n.get('title','')} {n.get('body','')}")]
        return list(reversed(ns))[:limit]

    def _auto_read_sweep(self) -> None:
        """`ui.auto_read_hours` > 0 ise info/system/test türü
        bildirimleri o süreden eskiyse okundu işaretler (approval/
        reminder/agent asla — onlar aksiyon bekler). Lazy: liste
        okumasında çalışır, ayrı thread gerekmez."""
        try:
            hours = float(_ui_setting("auto_read_hours", 0) or 0)
        except (TypeError, ValueError):
            return
        if hours <= 0:
            return
        cutoff = time.time() - hours * 3600
        kinds = {"info", "system", "test"}
        with self._xlock():
            data = self._load()
            ns = data.get("notifications", [])
            n = 0
            for note in ns:
                if not note.get("read") \
                        and note.get("kind") in kinds \
                        and float(note.get("ts") or 0) < cutoff:
                    note["read"] = True
                    n += 1
            if n:
                self._save(data)

    # -- susturulmuş başlık kalıpları -------------------------------------

    def muted_patterns(self) -> list[str]:
        return list(self._load().get("muted") or [])

    def mute_pattern(self, pattern: str) -> bool:
        """Başlık kalıbını sustur — eşleşen bildirimler akışa yazılır
        ama toast/SSE popup'ı çıkmaz (n.muted işaretlenir)."""
        pat = str(pattern or "").strip()[:120]
        if not pat:
            return False
        with self._xlock():
            data = self._load()
            muted = data.setdefault("muted", [])
            if pat in muted:
                return False
            muted.append(pat)
            data["muted"] = muted[-50:]
            self._save(data)
        return True

    def unmute_pattern(self, pattern: str) -> bool:
        with self._xlock():
            data = self._load()
            muted = data.get("muted") or []
            kept = [m for m in muted if m != pattern]
            if len(kept) == len(muted):
                return False
            data["muted"] = kept
            self._save(data)
        return True

    # -- kaçan hatırlatmalar + saatlik akış --------------------------------

    def missed(self) -> list[dict]:
        """Vadesi 30dk'dan fazla geçmiş, hâlâ ateşlenmemiş 'once'
        hatırlatıcıları — due() penceresi dışı kaldıkları için
        sessizce atlanırlardı; panelde görünür kılınır."""
        now = datetime.now()
        out = []
        for r in self.list(enabled_only=True):
            s = r.get("schedule") or {}
            if s.get("type") != "once" or not s.get("date"):
                continue
            try:
                dt = datetime.fromisoformat(
                    f"{s['date']}T{s.get('time') or '09:00'}")
            except (ValueError, TypeError):
                continue
            if dt >= now - timedelta(seconds=1800):
                continue
            last = r.get("last_fired")
            if last and last >= dt.timestamp():
                continue
            out.append(r)
        return out

    def notifications_hours(self, hours: float = 24) -> dict:
        """Son N saatin saatlik bildirim sayıları — journal/hours
        ile aynı 'saat önce' bucket düzeni (index 0 = içinde
        bulunulan saat; grafik eskiden yeniye çizer)."""
        hours = max(1.0, min(float(hours), 168.0))
        n = int(hours)
        now = time.time()
        cutoff = now - hours * 3600
        buckets = [0] * n
        unread = 0
        for note in self._load().get("notifications", []):
            try:
                ts = float(note.get("ts") or 0)
            except (TypeError, ValueError):
                continue
            if ts < cutoff:
                continue
            h = int((now - ts) // 3600)
            if h >= n:
                continue
            buckets[h] += 1
            if not note.get("read"):
                unread += 1
        return {"buckets": buckets, "hours": hours,
                "total": sum(buckets), "unread": unread}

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
