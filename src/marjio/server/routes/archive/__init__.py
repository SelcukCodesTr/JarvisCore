"""Arşiv arama + yetenek envanteri endpoint'leri."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from marjio.core.archive import archive
from marjio.core.quarantine import quarantine

router = APIRouter()


def _slash_meta() -> dict:
    """Komut → açıklama haritası (UI slash menüsü ikinci sütunu)."""
    try:
        from marjio.server.routes.chat._impl_toolreply import (
            SLASH_COMMAND_INFO)
        return dict(SLASH_COMMAND_INFO)
    except Exception:
        return {}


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
    from marjio.core.embeddings import embedder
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
    karantina — MARJIO Capabilities sayfasının Marjio uyarlaması."""
    from marjio.core import jobs as _jobs
    from marjio.core import skillpacks as _sp
    from marjio.core import skills as _sk
    from marjio.core import tooldiscovery as _td
    from marjio.core.mcp import mcp as _mcp

    tasks = _srv.task_queue.list()
    quar = quarantine.list()
    ct = _srv.customtools.list_tools()
    active = _srv._active_model(prefer_chat=True)

    skills = _sk.list_skills()
    sk_by = {}
    for s in skills:
        sk_by[s.get("status", "?")] = sk_by.get(s.get("status", "?"), 0) + 1
    mcp_servers = _mcp.status()
    # all_tools() ölü sunucularda ~60sn/blockleyebilir — envanter
    # sayfası spawn ödemesin; son bilinen tool_count kullanılır.
    mcp_tools = _mcp.tool_count_cached()
    # 24s günlük sağlığı — journal_stats 30sn önbellekli, ucuz.
    try:
        from marjio.server.routes.system import journal_stats as _js
        health = _js(hours=24)
        health = {"entries": health.get("entries", 0),
                  "errors": health.get("errors", 0),
                  "error_rate": health.get("error_rate", 0),
                  "policy_denials": health.get("policy_denials", 0)}
    except Exception:
        health = None
    # Politika override haritası — "kaç eylem tipi onay istiyor" özeti.
    try:
        ov = {getattr(t, "value", str(t)): bool(v)
              for t, v in
              (getattr(_srv.engine, "_approval_overrides", None)
               or {}).items()}
    except Exception:
        ov = {}
    return {
        "tools": sorted(_srv._TOOL_MAP.keys()),
        "custom_tools": [{"id": t["id"], "name": t["name"],
                          "enabled": t.get("enabled", True)}
                         for t in ct],
        "slash_commands": list(getattr(_srv, "SLASH_COMMANDS", [])),
        "slash_command_meta": _slash_meta(),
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
        "mcp": {"servers": len(mcp_servers),
                "enabled": sum(1 for s in mcp_servers if s.get("enabled")),
                "connected": sum(1 for s in mcp_servers if s.get("connected")),
                "tools": mcp_tools,
                "last_scan": max(
                    (float(s.get("tools_ts") or 0)
                     for s in mcp_servers), default=0) or None},
        "skills": {"total": len(skills), **sk_by},
        "packs": {"total": len(_sp.list_packs())},
        "candidates": {"pending": len(_td.list_candidates("pending"))},
        "policy": {"mode": _srv.engine.mode.value,
                   "finance_block": "aktif — istisnasız",
                   "approval_overrides": ov},
        "health_24h": health,
        # arka planda süren kurulum işleri (install/system-install)
        "installs_running": sum(
            1 for j in _jobs.list_jobs(50)
            if j.get("status") == "running"
            and j.get("kind") in ("install", "system-install")),
    }


@router.get("/api/capabilities/insights")
def capability_insights():
    """Kullanım sıklığı + sağlık + kullanılmayanlar + örtüşme —
    90g journal taramasından, 60sn önbellekli."""
    from marjio.core import capabilityinsights as _ci
    from marjio.core.mcp import mcp as _m
    return _ci.compute(_srv.journal, _srv.customtools.list_tools(),
                       _sk_list(), _m.list_servers())


def _sk_list() -> list:
    from marjio.core import skills as _s
    return _s.list_skills()


@router.get("/api/capabilities/export")
def capabilities_export():
    """Taşınabilir yetenek envanteri — custom tools + skills +
    paketler + MCP kayıtları tek JSON; başka kuruluma aktarmak için."""
    import time as _t
    from marjio.core import skillpacks as _sp
    from marjio.core import skills as _sk
    from marjio.core.mcp import mcp as _m
    return {"version": 1, "exported_at": _t.time(),
            "custom_tools": _srv.customtools.list_tools(),
            "skills": _sk.list_skills(),
            "packs": _sp.list_packs(),
            "mcp_servers": _m.list_servers()}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
