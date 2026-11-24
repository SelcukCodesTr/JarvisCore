"""P7 — tekrarlanan niyet → komut önerisi deposu.

Aynı kullanıcı isteği belirli bir eşiği (varsayılan 2) geçtiğinde sistem
proaktif olarak "bunu komut olarak kaydetmemi ister misin?" diye sorar.
Kayıt yaşam döngüsü: ``new → suggested → accepted | rejected``.

* Öneri sunulduktan sonra (``suggested_ts``) 10 dakika boyunca tekrar
  önerilmez; bu pencere aynı zamanda çıplak "evet" onayının bağlamıdır.
* Red, 30 günlük susturma süresi başlatır; süre dolunca kayıt sıfırlanır
  ve yeniden öğrenmeye açılır.
* Dosya ``data/intent_suggestions.json`` altında tutulur; yazma atomiktir
  (geçici dosya + ``os.replace``). Bozuk dosya boş depo olarak okunur.

Kullanım::

    from jarviscore.core.intentsuggest import store
    store.observe("durum raporu al")
    if store.should_suggest("durum raporu al"):
        text = store.suggest("durum raporu al")
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FILE = ROOT / "data" / "intent_suggestions.json"

HITS_THRESHOLD = 2
MAX_LEN = 120
SUGGEST_WINDOW = 600            # 10 dk — öneri bağlamı / tekrar önerme
SNOOZE_SECONDS = 30 * 24 * 3600  # red → 30 gün

# Türkçe I varyantları (İ/I/ı/i) tek "i" karşılığına katlanır.
# turkish.fold / intent._norm ile aynı tolerans: caps-lock veya farklı
# klavyeyle yazılmış aynı istek tek anahtarda birleşir.
_TURKISH_FOLD = str.maketrans({
    "İ": "i", "I": "i", "ı": "i", "i": "i",
    "Î": "i", "î": "i", "Ï": "i", "ï": "i",
})

# Yalnızca selamlama / kısa onay olan mesajlar niyet sayılmaz.
GREETINGS = frozenset({
    "merhaba", "selam", "selamlar", "hi", "hello", "hey",
    "selamun aleykum", "günaydın", "gunaydin", "iyi günler",
    "iyi gunler", "iyi akşamlar", "iyi aksamlar", "naber",
    "nasılsın", "nasilsin", "sa", "hoş geldin", "hos geldin",
    "evet", "hayır", "hayir", "tamam", "olur", "kabul",
    "onayla", "vazgeç", "vazgec", "sustur",
})

ACCEPT_WORDS = (
    "evet", "kabul", "olur", "tamam", "kaydet", "kaydeder",
    "komut yap", "komut olarak kaydet", "onayla", "onaylıyorum",
    "onayliyorum",
)
REJECT_WORDS = (
    "hayır", "hayir", "yok", "vazgeç", "vazgec", "sustur",
    "30 gün", "30 gun", "iptal", "reddet", "red",
)


def normalize(text: Any) -> str:
    """Niyet metnini karşılaştırılabilir tek biçime getirir.

    Türkçe harf katlaması, küçültme, noktalama temizliği, boşluk
    sıkıştırma ve en fazla ``MAX_LEN`` karakter kırpma uygulanır.
    """
    s = str(text or "").translate(_TURKISH_FOLD).lower()
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:MAX_LEN]


def is_ignored(normalized: str) -> bool:
    """Çok kısa ya da yalnızca selamlama içeren metinleri ayıklar."""
    return len(normalized) < 4 or normalized in GREETINGS


def _contains(text: str, phrase: str) -> bool:
    """Kelime sınırıyla (alt kelime olmadan) eşleştirir."""
    return bool(phrase) and f" {phrase} " in f" {text} "


def _contains_any(text: str, words: tuple[str, ...]) -> bool:
    return any(_contains(text, w) for w in words)


class IntentSuggestionStore:
    """Tekrarlanan niyetleri kalıcı JSON dosyasında izleyen depo."""

    def __init__(self, path: str | Path | None = None) -> None:
        # path verilmezse her erişimde _srv.DATA'ya bakılır — testler
        # monkeypatch ile veri dizinini değiştirebilir.
        self._explicit_path = Path(path) if path is not None else None
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        """Depo dosyası: açık path > ``_srv.DATA`` > repo/data."""
        if self._explicit_path is not None:
            return self._explicit_path
        try:
            from jarviscore.server import app as _srv
            data = getattr(_srv, "DATA", None)
            if data:
                return Path(data) / "intent_suggestions.json"
        except Exception:
            pass
        return DEFAULT_FILE

    # -- kalıcılık ---------------------------------------------------------

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            items = raw.get("items") if isinstance(raw, dict) else None
            if not isinstance(items, dict):
                return {}
            return {str(k): dict(v) for k, v in items.items()
                    if isinstance(v, dict)}
        except Exception:
            return {}

    def _save(self, items: dict[str, dict[str, Any]]) -> None:
        try:
            path = self.path
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(
                json.dumps({"items": items}, ensure_ascii=False, indent=2),
                encoding="utf-8")
            os.replace(tmp, path)
        except Exception:
            # Depo hatası sohbet akışını bozmamalı.
            pass

    # -- sorgulama ---------------------------------------------------------

    def all(self) -> list[dict[str, Any]]:
        """Tüm kayıtları ``key`` (normalize edilmiş niyet) ile döner."""
        out = [dict(rec, key=key) for key, rec in self._load().items()]
        out.sort(key=lambda r: float(r.get("last_ts", 0) or 0), reverse=True)
        return out

    def get(self, intent: str) -> dict[str, Any] | None:
        rec = self._load().get(normalize(intent))
        return dict(rec) if rec else None

    def pending(self) -> list[dict[str, Any]]:
        """Şu anda önerilebilir/önerilmiş durumdaki kayıtlar."""
        now = time.time()
        out = []
        for rec in self.all():
            if rec.get("status") != "suggested":
                continue
            if float(rec.get("snooze_until", 0) or 0) > now:
                continue
            out.append(rec)
        return out

    @staticmethod
    def _is_snoozed(rec: dict[str, Any], now: float) -> bool:
        return float(rec.get("snooze_until", 0) or 0) > now

    # -- yaşam döngüsü -----------------------------------------------------

    def observe(self, intent: str, now: float | None = None) -> dict[str, Any] | None:
        """Niyeti kaydeder / sayacı artırır; yok sayılırsa ``None`` döner."""
        key = normalize(intent)
        if not key or is_ignored(key):
            return None
        ts = float(now if now is not None else time.time())
        with self._lock:
            items = self._load()
            rec = items.get(key)
            if rec is None:
                rec = {
                    "intent": str(intent or "").strip()[:MAX_LEN],
                    "hits": 0,
                    "first_ts": ts,
                    "last_ts": ts,
                    "status": "new",
                    "snooze_until": 0.0,
                    "suggested_ts": 0.0,
                }
            else:
                snooze = float(rec.get("snooze_until", 0) or 0)
                if snooze and ts >= snooze:
                    # Susturma süresi doldu — sıfırdan öğren.
                    rec.update({"status": "new", "snooze_until": 0.0,
                                "suggested_ts": 0.0, "hits": 0})
            rec["hits"] = int(rec.get("hits", 0) or 0) + 1
            rec["last_ts"] = ts
            if (rec["status"] == "new"
                    and rec["hits"] >= HITS_THRESHOLD
                    and not self._is_snoozed(rec, ts)):
                rec["status"] = "suggested"
            items[key] = rec
            self._save(items)
            return dict(rec)

    def should_suggest(self, intent: str, now: float | None = None) -> bool:
        """Eşik geçildiyse ve öneri penceresi kapalıysa ``True``."""
        rec = self.get(intent)
        if not rec:
            return False
        ts = float(now if now is not None else time.time())
        if (int(rec.get("hits", 0) or 0) < HITS_THRESHOLD
                or rec.get("status") not in ("new", "suggested")
                or self._is_snoozed(rec, ts)):
            return False
        suggested = float(rec.get("suggested_ts", 0) or 0)
        if suggested and 0 <= ts - suggested < SUGGEST_WINDOW:
            # Yakın zamanda önerildi — tekrar sorma.
            return False
        return True

    def suggest(self, intent: str, now: float | None = None) -> str | None:
        """Öneriyi sunar; izinliyse Türkçe öneri metnini döner."""
        ts = float(now if now is not None else time.time())
        if not self.should_suggest(intent, now=ts):
            return None
        key = normalize(intent)
        with self._lock:
            items = self._load()
            rec = items.get(key)
            if not rec:
                return None
            rec["status"] = "suggested"
            rec["suggested_ts"] = ts
            items[key] = rec
            self._save(items)
            n = int(rec.get("hits", 0) or 0)
        return (f"Aynı isteği {n} kez yaptın. "
                "Bunu bir komut olarak kaydetmemi ister misin?")

    def is_valid_confirmation(self, intent: str, text: str,
                              now: float | None = None) -> str | None:
        """Onay sınıflandırması + bağlam kontrolü.

        Açık red her zaman geçerlidir. Açık kabul yalnızca son 10 dakikada
        bir öneri sunulmuşsa ``"accept"``; aksi halde ``"need_context"``.
        Onay/red ifadesi yoksa ``None``.
        """
        n_text = normalize(text)
        if not n_text:
            return None
        if _contains_any(n_text, REJECT_WORDS):
            return "reject"
        if not _contains_any(n_text, ACCEPT_WORDS):
            return None
        rec = self.get(intent)
        if not rec or rec.get("status") != "suggested":
            return "need_context"
        ts = float(now if now is not None else time.time())
        suggested = float(rec.get("suggested_ts", 0) or 0)
        if not suggested or ts < suggested or ts - suggested > SUGGEST_WINDOW:
            return "need_context"
        return "accept"

    def confirm(self, intent: str, accepted: bool,
                now: float | None = None) -> dict[str, Any] | None:
        """Öneriyi onaylar veya 30 günlük susturmayla reddeder."""
        key = normalize(intent)
        ts = float(now if now is not None else time.time())
        with self._lock:
            items = self._load()
            rec = items.get(key)
            if not rec:
                return None
            if accepted:
                rec["status"] = "accepted"
                rec["snooze_until"] = 0.0
            else:
                rec["status"] = "rejected"
                rec["snooze_until"] = ts + SNOOZE_SECONDS
                rec["suggested_ts"] = 0.0
            rec["last_ts"] = ts
            items[key] = rec
            self._save(items)
            return dict(rec)

    def attach_tool(self, intent: str, tool_id: str) -> None:
        """Kayıtlı özel komutun id'sini geri alma (undo) için saklar."""
        if not tool_id:
            return
        key = normalize(intent)
        with self._lock:
            items = self._load()
            rec = items.get(key)
            if not rec:
                return
            rec["tool_id"] = str(tool_id)
            items[key] = rec
            self._save(items)

    def resolve(self, intent: str) -> bool:
        """Kaydı siler — kayıt sonrası sıfırdan öğrenme için."""
        key = normalize(intent)
        with self._lock:
            items = self._load()
            if key not in items:
                return False
            del items[key]
            self._save(items)
            return True


# Route katmanı ve chat entegrasyonu için süreç geneli depo.
store = IntentSuggestionStore()
