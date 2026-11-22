"""Arşiv arama + yetenek envanteri endpoint'leri."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from jarviscore.core.archive import archive
from jarviscore.core.quarantine import quarantine
from jarviscore.server import app as _srv

router = APIRouter()


@router.get("/api/archive/search")
def archive_search(q: str, limit: int = 20,
                   conversation_id: str | None = None):
    """Tüm sohbet geçmişinde tam metin araması (SQLite FTS5)."""
    return {"items": archive.search(q, limit=limit,
                                    conversation_id=conversation_id),
            "total": archive.count()}


@router.get("/api/archive/semantic")
def archive_semantic(q: str, limit: int = 10,
                     conversation_id: str | None = None):
    """Anlamsal arama — bge-m3 embedding ile benzer mesajlar.

    FTS5'ten farklı olarak aynı kelimeler olmasa bile konuyu yakalar
    ("araba" sorusuna "otomobil" içeren eski mesajı bulabilir).
    """
    from jarviscore.core.embeddings import embedder
    if not embedder.available():
        raise HTTPException(503, "Embedding modeli kurulu değil "
                                 "(bge-m3 GGUF)")
    vecs = embedder.embed([q])
    if not vecs:
        raise HTTPException(503, "Embedding servisi yanıt vermiyor")
    return {"items": archive.semantic_search(
                vecs[0], limit=limit, conversation_id=conversation_id),
            "embedded": archive.embedded_count(),
            "total": archive.count()}


@router.get("/api/capabilities")
def capabilities():
    """Tek listede yetenek envanteri: araçlar, medya, modeller, kuyruk,
    karantina — JARVIS Capabilities sayfasının JarvisCore uyarlaması."""
    tasks = _srv.task_queue.list()
    quar = quarantine.list()
    ct = _srv.customtools.list_tools()
    active = _srv._active_model(prefer_chat=True)
    return {
        "tools": sorted(_srv._TOOL_MAP.keys()),
        "custom_tools": [{"id": t["id"], "name": t["name"],
                          "enabled": t.get("enabled", True)}
                         for t in ct],
        "slash_commands": ["/yardim", "/konus", "/dinle", "/video",
                           "/checkpoint", "/onay", "/onay-tum", "/reddet",
                           "/oku", "/yaz", "/ls", "/calistir", "/site",
                           "/ara", "/modeller", "/model", "/test",
                           "/pano", "/ekip", "/tartisma", "/araştır"],
        "media": _srv.media.status(),
        "models": {"total": len(_srv.models.all()),
                   "enabled": len(_srv.models.all(enabled_only=True)),
                   "active": active.name if active else None},
        "tasks": {"total": len(tasks),
                  "queued": sum(1 for t in tasks if t["status"] == "queued"),
                  "running": sum(1 for t in tasks
                                 if t["status"] == "running"),
                  "interrupted": sum(1 for t in tasks
                                     if t["status"] == "interrupted")},
        "quarantine": {"total": len(quar),
                       "pending": sum(1 for r in quar
                                      if r.get("verdict") == "pending")},
        "policy": {"mode": _srv.engine.mode.value,
                   "finance_block": "aktif — istisnasız"},
    }
