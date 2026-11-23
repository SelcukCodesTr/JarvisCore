"""Niyet algılama, web araştırması ve hafıza konsolidasyonu endpoint'leri.

Faz C3: app.py içindeki son satır içi endpoint'ler buraya taşındı.
"""
from __future__ import annotations

from fastapi import APIRouter

from jarviscore.core import intent as _intent
from jarviscore.core import websearch as _websearch
from jarviscore.core.memory_consolidation import (
    MemoryConsolidator, default_embed_fn)
from jarviscore.server import app as _srv

router = APIRouter()


@router.post("/api/intent")
def api_intent(body: dict):
    """Niyet algılama — orkestratör/ajan modelleri için."""
    text = body.get("text", "")
    intent = _intent.classify(text)
    return {"intent": intent, "norm": _intent._norm(text),
            "continue": _intent.resolve_intent(
                text, body.get("last_intent"), body.get("last_topic"))}


@router.post("/api/websearch")
def api_websearch(body: dict):
    query = body.get("query", "").strip()
    results = _websearch.websearch.search(query, limit=int(body.get("limit", 5)))
    return {"query": query, "results": results}


@router.post("/api/webfetch")
def api_webfetch(body: dict):
    url = body.get("url", "")
    out = _websearch.websearch.fetch_url(url)
    _srv.journal.append("web", f"[webfetch] {url} — {out.get('title', '?')[:80]}",
                        data={"url": url, "title": out.get("title", ""),
                              "text_len": len(out.get("text", ""))})
    return out


@router.get("/api/websearch/config")
def api_websearch_config():
    return _websearch.WebSearchEngine.get_config()


@router.post("/api/websearch/config")
def api_websearch_config_set(body: dict):
    ok = _websearch.websearch.set_config(body.get("key", ""),
                                         body.get("value"))
    return {"ok": ok, "config": _websearch.WebSearchEngine.get_config()}


@router.post("/api/memory/consolidate")
def api_memory_consolidate():
    # Embedding servisi yoksa default_embed_fn None döner; pruning çalışır.
    consolidator = MemoryConsolidator(_srv.memory)
    stats = consolidator.consolidate(embed_fn=default_embed_fn(), journal=True)
    _srv.journal.append("memory", "[hafiza-konsolidasi]", data=stats)
    return stats
