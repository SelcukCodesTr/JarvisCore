"""Persona: Marjio'in benlik kaydı + kullanıcı profili + öğrenme.

İki yönlü bellek:
- marjio: çalışma süresi, ilk aktivite, kod tabanı, öğrendikleri,
  benimsediği/seçtiği şeyler (kendi eylemlerinden türeyen içgörüler)
- user: sohbette öğrenilen tercihler, gerçekler, düzeltmeler
- world: dış dünyadan öğrenilenler (ziyaret edilen URL'ler, araçlar)

Öğrenme deterministiktir — model çağrısı gerektirmez; journal ve
eşleşme kuralları kullanılır. Her kayıt kaynak + zaman + güvenle saklanır.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any


class PersonaStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text(
                json.dumps({"born_ts": time.time(), "entries": []},
                           ensure_ascii=False, indent=2), encoding="utf-8")

    def _load(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {"born_ts": time.time(), "entries": []}

    def _save(self, data: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)

    # -- kayıt ----------------------------------------------------------------

    def learn(self, scope: str, kind: str, text: str, *,
              source: str = "", confidence: float = 0.6) -> dict | None:
        """scope: marjio | user | world. Aynı metin zaten varsa atlanır."""
        text = " ".join(str(text).split())[:400]
        if not text:
            return None
        data = self._load()
        for e in data["entries"]:
            if (e["scope"] == scope and e["kind"] == kind
                    and e["text"].lower() == text.lower()):
                e["seen"] = e.get("seen", 1) + 1
                e["confidence"] = min(1.0, e.get("confidence", 0.6) + 0.1)
                self._save(data)
                return e
        entry = {"id": uuid.uuid4().hex[:10], "ts": time.time(),
                 "scope": scope, "kind": kind, "text": text,
                 "source": source, "confidence": confidence,
                 "seen": 1}
        data["entries"].append(entry)
        self._save(data)
        return entry

    def entries(self, scope: str | None = None, *,
                limit: int = 200) -> list[dict]:
        data = self._load()
        out = [e for e in data["entries"]
               if scope is None or e["scope"] == scope]
        return sorted(out, key=lambda e: -e["ts"])[:limit]

    def update(self, entry_id: str, text: str) -> dict | None:
        """Öğrenilen kaydın metnini düzeltir (kullanıcı 'yanlış'
        demeden önce manuel düzeltme yolu)."""
        text = " ".join(str(text).split())[:400]
        if not text:
            return None
        data = self._load()
        for e in data["entries"]:
            if e["id"] == entry_id:
                e["text"] = text
                e["ts"] = time.time()
                self._save(data)
                return e
        return None

    def forget(self, entry_id: str) -> bool:
        data = self._load()
        before = len(data["entries"])
        data["entries"] = [e for e in data["entries"]
                           if e["id"] != entry_id]
        if len(data["entries"]) != before:
            self._save(data)
            return True
        return False

    def cleanup_junk(self) -> int:
        """K1 - gecerli olmayan ad kayitlarini temizler; dondurdugu sayiyi
        dondurur. Extractor sikildirildi; learn() artik bunlari almamaya
        devam eder; bu metod mevcut veriyi tasfiye eder."""
        data = self._load()
        entries = data.get("entries") or []
        kept: list[dict] = []
        removed = 0
        for e in entries:
            drop = False
            if e.get("scope") == "user" and e.get("kind") == "ad":
                m = re.match(r"(?i)^ad:\s*(.+)$", str(e.get("text") or ""))
                if m:
                    val = m.group(1).strip(" .,:;")
                    v = val.strip().lower()
                    first_word = v.split(" ")[0] if v else ""
                    if (not v or v in self._AD_JUNK_VALUES
                            or v in self._AD_STOPWORDS
                            or first_word in self._AD_STOPWORDS):
                        drop = True
            if not drop:
                kept.append(e)
        if len(kept) != len(entries):
            data["entries"] = kept
            self._save(data)
            removed = len(entries) - len(kept)
        return removed

    # -- öğrenme çıkarımı ------------------------------------------------------

    _USER_FACT_RES = [
        # açık tercih/gerçek kalıpları — ilk eşleşen grup kazanır
        (re.compile(r"(?i)\bad[iı]m\b\s+([a-zçğıöşü]{2,40})"), "ad"),
        (re.compile(r"(?i)\b(?:bana göre|tercihim|sevdiğim|seviyorum|"
                    r"istemiyorum|hoşlanmıyorum|istemezdim)\b[:：]?\s*"
                    r"(.{4,160})"), "tercih"),
        (re.compile(r"(?i)\b(?:benim|ben)\s+(?:bir\s+)?"
                    r"(\w[\wçığıöşü\- ]{2,40}?)\s+(?:çalışıyorum|"
                    r"okuyorum|yazıyorum|kullanıyorum|yapıyorum|"
                    r"öğreniyorum|geliştiriyorum)"), "iş"),
        (re.compile(r"(?i)\b(?:doğum|yaşım|memleket|şehir|dil)\b[:：]?\s*"
                    r"(.{2,80})"), "bilgi"),
    ]

    _AD_STOPWORDS = frozenset({
        "ne", "kim", "nedir", "neden", "nedence", "meslek", "isim", "soyisim",
        "bana", "benden", "benim", "ben", "ad", "tamam", "bitti", "tamamland",
        "tamamlandı", "tamamlandim", "net", "çıkar", "cikar", "plan", "planı",
        "planın", "planını", "strateji", "fikir", "oneri", "gore",
    })
    _AD_JUNK_VALUES = frozenset({
        "ne", "kim", "nedir", "neden", "nedence", "meslek", "isim", "soyisim",
        "bana", "benden", "benim", "ben", "ad", "tamam", "bitti", "tamamland",
        "tamamlandı", "tamamlandim", "net", "çıkar", "cikar", "plan", "planı",
        "planın", "planını", "strateji", "fikir", "oneri", "gore",
        "planını net çıkar", "planın net çıkar", "plan net çıkar", "plan net cikar",
    })
    _CORRECT_RE = re.compile(
        r"(?i)\b(yanlış|yanlis|hata|hatalı|olmaz|hayır|degil|değil|"
        r"tekrar|bunu demedim|kastım|kastettim|anlamadın|düzelt)\b")
    _REMEMBER_RE = re.compile(
        r"(?i)(?:bunu\s+)?(?:hatırla|öğren|aklında\s+tut|kaydet)\b"
        r"[:：]?\s*(.{4,300})")
    _URL_RE = re.compile(r"https?://[^\s\"'<>\)]]+")


    def learn_from_exchange(self, user_msg: str, reply: str,
                            sources: list[dict] | None = None,
                            tool_names: list[str] | None = None,
                            *, project_id: str | None = None) -> int:
        """Tek sohbet turundan öğrenme — deterministik, model çağrısız.
        Dönen: bu turda eklenen/güncellenen kayıt sayısı."""
        n = 0
        low = user_msg.lower()

        # açık 'hatırla' komutu → kullanıcı gerçeği
        m = self._REMEMBER_RE.search(user_msg)
        if m and not low.startswith(("/", "http")):
            fact = m.group(1).strip().rstrip(".")
            if len(fact) >= 4:
                if self.learn("user", "fact", fact,
                              source="explicit", confidence=0.95):
                    n += 1

        # kullanıcı düzeltmesi → 'yanıldı' kaydı (öğrenme sinyali)
        if self._CORRECT_RE.search(user_msg) and len(user_msg) > 8:
            ctx = user_msg[:220]
            if self.learn("user", "duzeltme", ctx,
                          source="chat", confidence=0.7):
                n += 1

        # tercih/gerçek kalıpları
        for rx, kind in self._USER_FACT_RES:
            m = rx.search(user_msg)
            if m:
                val = (m.group(1) if m.lastindex else m.group(0)).strip(" .,:;")
                if kind == "ad" and (
                        not val or val.lower() in self._AD_STOPWORDS
                        or val.lower() in self._AD_JUNK_VALUES):
                    val = ""
                fact = f"{kind}: {val[:160]}"
                if val and self.learn("user", kind, fact,
                                      source="chat", confidence=0.65):
                    n += 1
                break

        # dünya bilgisi: ziyaret edilen / getirilen kaynaklar
        for s in (sources or [])[:12]:
            url = s.get("url", "")
            if url and self.learn(
                    "world", "visited",
                    f"{s.get('title') or url[:80]} — {url[:160]}",
                    source="web", confidence=0.8):
                n += 1

        # marjio deneyimi: hangi araçları kullandı
        for t in (tool_names or []):
            if self.learn("marjio", "tool_used", t,
                          source="agent", confidence=0.9):
                n += 1

        # marjio öz-değerlendirme: hata/başarısızlık kalıpları yanıtta
        if re.search(r"(?i)(başarısız|hata oluştu|denemedim|yapamadım|"
                     r"üzgünüm)", reply or ""):
            if self.learn("marjio", "difficulty",
                          f"zorluk: {user_msg[:160]}",
                          source="self", confidence=0.6):
                n += 1

        return n

    # -- benlik istatistikleri -------------------------------------------------

    @staticmethod
    def _count_loc(root: Path) -> int:
        total = 0
        try:
            for p in root.rglob("*"):
                if p.suffix in (".py", ".html", ".js", ".css") \
                        and p.is_file() and "__pycache__" not in str(p):
                    try:
                        total += sum(1 for _ in
                                     p.open(encoding="utf-8",
                                            errors="replace"))
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    def note_code_delta(self, added: int, removed: int) -> dict:
        """Kod churn istatistiği — yazılan/silinen satır toplamları.

        ToolLayer.on_code_delta geri çağrısından beslenir; persona.json
        içinde code_stats olarak saklanır (mevcut LOC ayrıca _loc_count
        ile hesaplanır)."""
        added, removed = int(added or 0), int(removed or 0)
        if not (added or removed):
            return self._load().get("code_stats", {})
        data = self._load()
        st = data.setdefault("code_stats",
                             {"added": 0, "removed": 0})
        st["added"] = int(st.get("added", 0)) + added
        st["removed"] = int(st.get("removed", 0)) + removed
        self._save(data)
        return st

    def note_loc(self, loc: int) -> int:
        """Kod tabanı zirvesini günceller — sayaç hiç düşmez."""
        data = self._load()
        peak = int(data.get("loc_peak") or 0)
        if loc > peak:
            data["loc_peak"] = loc
            self._save(data)
            peak = loc
        return peak

    def marjio_stats(self, *, uptime_seconds: float | None = None,
                     journal_first_ts: float | None = None,
                     test_stats: dict | None = None) -> dict[str, Any]:
        data = self._load()
        entries = data.get("entries", [])
        j_entries = [e for e in entries if e["scope"] == "marjio"]
        # first_activity_ts bir kez yazılır, sonra değişmez —
        # journal tail dönerek ilk kayıt pencereden düşse bile
        # tarih kaymaz (kullanıcı talebi: sabit başlangıç tarihi).
        fa_ts = data.get("first_activity_ts")
        if not fa_ts:
            fa_ts = journal_first_ts or data.get("born_ts")
            if fa_ts:
                data["first_activity_ts"] = fa_ts
                self._save(data)
        return {
            "born_ts": data.get("born_ts"),
            "uptime_seconds": uptime_seconds,
            "first_activity_ts": fa_ts,
            "learned_count": len(entries),
            "loc_peak": int(data.get("loc_peak") or 0),
            "code_stats": data.get("code_stats") or {},
            "marjio_entries": len(j_entries),
            "tools_used": len({e["text"] for e in j_entries
                               if e["kind"] == "tool_used"}),
            "world_sources": len({e["text"] for e in entries
                                  if e["scope"] == "world"}),
            "tests": test_stats or {},
        }

    def user_profile(self) -> dict[str, Any]:
        entries = self.entries("user", limit=100)
        by_kind: dict[str, list] = {}
        for e in entries:
            by_kind.setdefault(e["kind"], []).append(e)
        return {"entries": entries, "by_kind": by_kind,
                "corrections": [e for e in entries
                                if e["kind"] == "duzeltme"][:20]}
