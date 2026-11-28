"""N1 — bağlam görünürlüğü + kontrolü: `/api/context`, `/api/context/drop`.

Bağlam şeridine (`#ctx-chip`) tıklandığında panel açar: sohbete yüklü
mesajlar, dosyalar, token tahmini ve "şunu unut" (dışarı atılan mesaj
indeksleri). İndeksler konuşmanın **ham** mesaj listesine göredir;
`ConversationStore.history()` aynı indeksleri model bağlamından eler.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel


router = APIRouter()

_FILE_RE = re.compile(
    r"[\w\-\.]+\.(?:py|js|ts|md|json|yaml|yml|txt|html|css|pdf|docx)"
    r"[\w\-\.]*")


def _extract_files(msgs: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for m in msgs:
        txt = str(m.get("content") or "")
        for f in _FILE_RE.findall(txt):
            if f not in out:
                out.append(f)
    return out[:20]


def _resolve_cid(conversation_id: str = "") -> str:
    store = _srv.conversations
    if conversation_id:
        return conversation_id
    lst = store.list()
    return lst[0]["id"] if lst else ""


@router.get("/api/context")
def context_get(conversation_id: str = ""):
    """Şu anki bağlam özeti: sohbet, mesajlar, dosyalar, token tahmini."""
    store = _srv.conversations
    cid = _resolve_cid(conversation_id)
    c = store.get(cid) if cid else None
    raw = (c or {}).get("messages", [])
    pairs = [{"role": m["role"], "content": m.get("content") or ""}
             for m in raw if m.get("role") in ("user", "assistant")]
    excluded = {i for i in (c or {}).get("excluded_indexes", [])
                if isinstance(i, int)}
    files = _extract_files(pairs)
    tokens = max(1, (len("\n".join(m["content"] for m in pairs)) + 3) // 4)
    out_msgs = [
        {"i": i, "role": m["role"],
         "text": (m.get("content") or "")[:240]}
        for i, m in enumerate(raw)
        if m.get("role") in ("user", "assistant")
    ]
    try:
        limit = int(_srv.settings.get("models", "ctx_size", 8192))
    except Exception:
        limit = 8192
    return {
        "conversation_id": cid,
        "message_count": len(pairs),
        "files": files,
        "files_count": len(files),
        "tokens": tokens,
        "limit": limit,
        "excluded_indexes": sorted(excluded),
        "msgs": out_msgs,
    }


class DropIn(BaseModel):
    conversation_id: str = ""
    indexes: list[int] = []
    restore: bool = False


@router.post("/api/context/drop")
def context_drop(body: DropIn):
    """Mesajları bağlamdan düşürür — veya `restore` ile geri getirir."""
    store = _srv.conversations
    cid = _resolve_cid(body.conversation_id)
    if not cid:
        return {"ok": False, "message": "Sohbet bulunamadı"}
    if body.restore:
        added = store.remove_excluded_indexes(cid, body.indexes)
        msg = f"{len(body.indexes)} mesaj bağlama geri eklendi."
    else:
        added = store.add_excluded_indexes(cid, body.indexes)
        msg = f"{len(added)} mesaj bağlamdan düşürüldü."
    return {"ok": True, "conversation_id": cid, "excluded_indexes": added,
            "message": msg}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
