"""Hafıza konsolidasyonu motoru — MemoryStore bütünselliği.

* pruning: staleness/limits — son 30 gün değişmedi, refs < 2, confidence
  < 0.25; 365 günden geçmiş değiştirilmemiş, confidence < 0.05; MAX_ENTRIES
  12000 ustası.
* merging: embeddings (dual encoder) ile 0.93 altında benzemeyen gruplar
  — güvenli yükselteni (victim) silip en yüksek güveni kurban olarak
  tutar, ref_count yükseltir, total merged/removed sayısı.
* summary journal: data/memory_summary.json — consolidate stats.
* events journal: data/memory_events.jsonl — her consolidate.

Consolidator:
    stats = consolidate(memory_store, embed_fn=dual_encoder, journal=True)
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
SUMMARY_FILE = ROOT / "data" / "memory_summary.json"

PRUNE_DAYS = 365
PRUNE_CONFIDENCE = 0.05
MIN_CONFIDENCE = 0.25
MAX_ENTRIES = 12_000


def _cos_sim(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]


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
        now = time.time()
        out = []
        for e in entries:
            age_days = (now - float(e.get("ts", now))) / 86400
            refs = int(e.get("ref_count", 0))
            conf = float(e.get("confidence", 1.0))
            if (age_days > self.prune_days and refs < 2
                    and conf < PRUNE_CONFIDENCE) \
                    or (refs == 0 and conf == 0):
                out.append(e.get("id", ""))
        return out

    def _prune_excess(self, entries: list[dict[str, Any]]) -> list[str]:
        if len(entries) <= MAX_ENTRIES:
            return []
        entries.sort(key=lambda e: float(e.get("ts", 0)))
        return [e.get("id", "") for e in entries[:len(entries) - MAX_ENTRIES]]

    # -- merging -----------------------------------------------------------

    def _merge_semantic(self, entries: list[dict[str, Any]],
                        embed_fn) -> list[str]:
        """Döngüsel gruplandırma: 0.93 benzerlik üzeri gelenleri victim'a
        birleştirir (en güvenli kurbanı seçer, ref_count'u yükseltir)."""
        by_kind: dict[str, list[dict]] = {}
        for e in entries:
            by_kind.setdefault(e.get("kind", "?"), []).append(e)
        removed = []
        for group in by_kind.values():
            if len(group) < 2 or not embed_fn:
                continue
            embeds = [embed_fn(e.get("content", "")) for e in group]
            n = len(group)
            done = set()
            for i in range(n):
                if i in done or not embeds[i]:
                    continue
                for j in range(i + 1, n):
                    if j in done or not embeds[j]:
                        continue
                    if _cos_sim(embeds[i], embeds[j]) > 0.93:
                        victim = group[j] if \
                            group[j].get("confidence", 0) >= \
                            group[i].get("confidence", 0) else group[i]
                        if not victim.get("ref_count"):
                            victim["ref_count"] = 1
                        removed.append(victim.get("id", ""))
                        done.add(j)
        for rid in removed:
            self.store.forget(rid)
        return removed

    # -- journal -----------------------------------------------------------

    def _journal(self, rec: dict[str, Any]) -> None:
        try:
            EVENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            rec.setdefault("ts", time.time())
            with open(EVENTS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def consolidate(self, embed_fn=None, journal: bool = True) -> dict[str, Any]:
        entries = self.store.recall(limit=MAX_ENTRIES * 4)
        pruned = self._prune_stale(entries)
        removed = self._merge_semantic(entries, embed_fn)
        removed += [x for x in self._prune_excess(self.store.recall(limit=MAX_ENTRIES * 4)) if x not in removed]

        summary = {
            "total_entries": len(self.store.recall(limit=MAX_ENTRIES * 4)),
            "pruned": len(pruned),
            "merged_removed": len(removed),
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
