"""Hafıza konsolidasyonu motoru — MemoryStore bütünselliği.

* pruning: iki kademe — (1) 30 günden eski, refs<2 ve confidence<0.25,
  (2) 365 günden eski confidence<0.05; ayrıca refs==0 ve conf==0 bozuk
  kayıtlar. MAX_ENTRIES 12000 üstü en eskiler atılır.
* merging: embeddings (dual encoder) ile cos_sim > 0.93 olan gruplar —
  en yüksek güvenilirlikli kayıt hayatta kalır (survivor), diğerlerinin
  ref_count'u ona devredilip silinir; toplam merged/removed sayılır.
* summary journal: data/memory_summary.json — consolidate stats.
* events journal: data/memory_events.jsonl — her consolidate.

Consolidator:
    stats = consolidate(memory_store, embed_fn=dual_encoder, journal=True)

API endpoint'i `default_embed_fn()` kullanır; embedding servisi yoksa
semantik birleştirme atlanır ve pruning çalışmaya devam eder.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any

from .memory import MemoryStore

ROOT = Path(__file__).resolve().parents[3]
EVENTS_FILE = ROOT / "data" / "memory_events.jsonl"
FEEDBACK_FILE = ROOT / "data" / "feedback.jsonl"


def record_feedback(vote: str, text: str = "", detail: str = "") -> None:
    """O6 — sonuç geri bildirimini konsolidasyona sinyal olarak yazar.

    Her satır bir oy kaydıdır; `consolidate()` çağrısı bu dosyayı okuyup
    olumlu/olumsuz eğilimi özetleyebilir. Kullanıcı verisi silinmez.
    """
    try:
        rec = {"ts": time.time(), "vote": "up" if vote == "up" else "down",
               "text": str(text)[:300], "detail": str(detail)[:300]}
        FEEDBACK_FILE.parent.mkdir(parents=True, exist_ok=True)
        with FEEDBACK_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def feedback_summary(limit: int = 200) -> dict[str, int]:
    """Son oy kayıtlarının özeti (konsolidasyon sinyali)."""
    up = down = 0
    try:
        lines = FEEDBACK_FILE.read_text(encoding="utf-8").splitlines()[-limit:]
        for line in lines:
            r = json.loads(line)
            if r.get("vote") == "up":
                up += 1
            else:
                down += 1
    except Exception:
        pass
    return {"up": up, "down": down, "total": up + down}
SUMMARY_FILE = ROOT / "data" / "memory_summary.json"

PRUNE_DAYS = 365
PRUNE_CONFIDENCE = 0.05
MIN_DAYS = 30
MIN_CONFIDENCE = 0.25
MAX_ENTRIES = 12_000
MERGE_SIMILARITY = 0.93


def _cos_sim(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]


def default_embed_fn():
    """EmbedServer için süreç başına önbellekli text→vector çağırıcısı.

    Embedding servisi kurulu değilse None döner; bu durumda konsolidasyon
    yalnızca pruning/sayım yapar, hata fırlatmaz.
    """
    try:
        from .embeddings import embedder
        if not embedder.available():
            return None
    except Exception:
        return None
    cache: dict[str, list[float] | None] = {}

    def _embed(text: str):
        key = str(text or "")
        if key not in cache:
            try:
                vecs = embedder.embed([key])
                cache[key] = vecs[0] if vecs else None
            except Exception:
                cache[key] = None
        return cache[key]

    return _embed


class MemoryConsolidator:
    def __init__(self, store: MemoryStore,
                 prune_days: int = PRUNE_DAYS) -> None:
        self.store = store
        self.prune_days = prune_days

    def stats(self) -> dict[str, Any]:
        entries = self.store.recall(limit=MAX_ENTRIES * 4)
        kinds: dict[str, int] = {}
        sources: dict[str, int] = {}
        for e in entries:
            kinds[e.get("kind", "?")] = kinds.get(e.get("kind", "?"), 0) + 1
            sources[e.get("source", "?")] = sources.get(e.get("source", "?"), 0) + 1
        return {"total": len(entries), "kinds": kinds, "sources": sources}

    # -- pruning -----------------------------------------------------------

    def _prune_stale(self, entries: list[dict[str, Any]]) -> list[str]:
        """İki kademeli eskime kuralı + bozuk kayıt temizliği."""
        now = time.time()
        out = []
        for e in entries:
            try:
                age_days = (now - float(e.get("ts", now))) / 86400
                refs = int(e.get("ref_count", 0) or 0)
                conf = float(e.get("confidence", 1.0) or 0.0)
            except (TypeError, ValueError):
                out.append(e.get("id", ""))
                continue
            stale_recent = (age_days > MIN_DAYS and refs < 2
                            and conf < MIN_CONFIDENCE)
            stale_old = age_days > self.prune_days and conf < PRUNE_CONFIDENCE
            broken = refs == 0 and conf == 0
            if stale_recent or stale_old or broken:
                out.append(e.get("id", ""))
        return [rid for rid in out if rid]

    def _prune_excess(self, entries: list[dict[str, Any]]) -> list[str]:
        if len(entries) <= MAX_ENTRIES:
            return []
        entries.sort(key=lambda e: float(e.get("ts", 0)))
        return [e.get("id", "") for e in entries[:len(entries) - MAX_ENTRIES]
                if e.get("id")]

    # -- merging -----------------------------------------------------------

    def _bump_refs(self, rid: str, amount: int) -> None:
        """Hayatta kalan kaydın ref_count'unu kalıcı olarak artır."""
        if not rid or amount <= 0:
            return
        try:
            data = self.store._load()
            for e in data.get("entries", []):
                if e.get("id") == rid:
                    e["ref_count"] = int(e.get("ref_count", 0) or 0) + amount
                    self.store._save(data)
                    return
        except Exception:
            pass

    def _merge_semantic(self, entries: list[dict[str, Any]],
                        embed_fn) -> list[str]:
        """cos_sim > 0.93 olan kümeleri tek kayda indirger.

        En yüksek confidence'lı kayıt survivor olarak kalır; kurbanların
        referans sayıları survivor'a devredilir ve kimlikleri silinmek
        üzere döndürülür (silme `consolidate()` tarafından yapılır).
        """
        by_kind: dict[str, list[dict]] = {}
        for e in entries:
            by_kind.setdefault(e.get("kind", "?"), []).append(e)
        removed: list[str] = []
        for group in by_kind.values():
            if len(group) < 2 or not embed_fn:
                continue
            embeds: list[list[float] | None] = []
            for e in group:
                try:
                    embeds.append(embed_fn(e.get("content", "")))
                except Exception:
                    embeds.append(None)
            n = len(group)
            done: set[int] = set()
            for i in range(n):
                if i in done or not embeds[i]:
                    continue
                cluster = [i]
                for j in range(i + 1, n):
                    if j in done or not embeds[j]:
                        continue
                    if _cos_sim(embeds[i], embeds[j]) > MERGE_SIMILARITY:
                        cluster.append(j)
                if len(cluster) < 2:
                    continue
                survivor_idx = max(
                    cluster,
                    key=lambda k: (float(group[k].get("confidence", 0) or 0), -k))
                survivor = group[survivor_idx]
                for k in cluster:
                    done.add(k)
                    if k == survivor_idx:
                        continue
                    victim = group[k]
                    refs = max(1, int(victim.get("ref_count", 0) or 0))
                    self._bump_refs(survivor.get("id", ""), refs)
                    rid = victim.get("id", "")
                    if rid:
                        removed.append(rid)
        return list(dict.fromkeys(removed))

    # -- journal -----------------------------------------------------------

    def _journal(self, rec: dict[str, Any]) -> None:
        try:
            EVENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            rec.setdefault("ts", time.time())
            from jarviscore.core.rotate import rotate_if_big
            rotate_if_big(EVENTS_FILE, 5 * 1024 * 1024, keep=3)
            with open(EVENTS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def consolidate(self, embed_fn=None, journal: bool = True) -> dict[str, Any]:
        entries = self.store.recall(limit=MAX_ENTRIES * 4)
        pruned = self._prune_stale(entries)
        merged = self._merge_semantic(entries, embed_fn)
        excess = self._prune_excess(self.store.recall(limit=MAX_ENTRIES * 4))
        removed = list(dict.fromkeys(pruned + merged + excess))
        for rid in removed:
            self.store.forget(rid)

        summary = {
            "total_entries": len(self.store.recall(limit=MAX_ENTRIES * 4)),
            "pruned": len(pruned),
            "merged_removed": len(merged),
            "excess_removed": len(excess),
            "semantic_merge": bool(embed_fn),
            "last_run": time.time(),
        }
        try:
            SUMMARY_FILE.parent.mkdir(parents=True, exist_ok=True)
            SUMMARY_FILE.write_text(
                json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
        if journal:
            self._journal(summary)
        return summary
