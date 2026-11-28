"""Yerleşik araç çağrısı + git checkpoint endpoint'leri.

_TOOL_MAP ve _quarantine_tool app.py'de kalır — chat akışı ve
/api/capabilities de kullanıyor.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.server.schemas import ToolCallIn  # noqa: F401 — C16: app import'u tetiklemez
from marjio.server import approval_tokens

router = APIRouter()


def _approval_payload(body: ToolCallIn) -> dict:
    return body.model_dump(exclude={"approved", "approval_token"})


def _tool_fn(tool: str):
    # Ürün profili gating — aracın minimum paketi karşılanmıyorsa
    # _TOOL_MAP'e hiç bakmadan reddet (API üzerinden de kapalı).
    from marjio.core import profile as _prof  # noqa: PLC0415
    if not _prof.tool_allowed(tool):
        raise HTTPException(
            403, f"`{tool}` aracı '{_prof.current()}' profiline "
                 "dahil değil")
    fn = _srv._TOOL_MAP.get(tool)
    if not fn:
        raise HTTPException(400, f"Bilinmeyen araç: {tool}. "
                            f"Seçenekler: {sorted(_srv._TOOL_MAP)}")
    return fn


@router.post("/api/tools/approve")
def tool_approve(body: ToolCallIn):
    """S30/F2 — onay kararını sunucu verir; istemci bayrak değil.

    Önce aynı çağrıyı ``approved=False`` ile çalıştırıp kararı alır; gerçek
    onay gerekliyse çağrının parmak izine bağlı, tek kullanımlık jeton
    üretir. Bu endpoint admin kapsamına kapalıdır — `write` scope jeton
    üretemez.
    """
    result = _tool_fn(body.tool)(_srv.tools,
                                 body.model_copy(update={"approved": False}))
    out = result.to_dict()
    if (out.get("data") or {}).get("pending_approval"):
        out["approval_token"] = approval_tokens.issue(_approval_payload(body))
    else:
        out["approval_token"] = None
    return out


@router.post("/api/tools/call")
def tool_call(body: ToolCallIn):
    fn = _tool_fn(body.tool)
    if body.approved and not approval_tokens.consume(
            body.approval_token, _approval_payload(body)):
        # İstemci kendi onay bayrağını veremez — kararı yeniden göster.
        result = fn(_srv.tools, body.model_copy(update={"approved": False}))
        out = result.to_dict()
        data = out.setdefault("data", {})
        data.setdefault("pending_approval", True)
        data.setdefault("hint", "Önce /api/tools/approve ile onay jetonu alın.")
        return out
    result = fn(_srv.tools, body)
    return result.to_dict()


class CheckpointIn(BaseModel):
    repo: str = "."
    project_id: str | None = None


@router.post("/api/git/checkpoint")
def git_checkpoint(body: CheckpointIn):
    """Git checkpoint — `/checkpoint` komutunun REST karşılığı.

    Değişiklik yoksa commit atmaz; varsa add+commit RUN_COMMAND
    politika kapısından geçer (kısıtlı modda onay kuyruğuna düşer).
    """
    return _srv._checkpoint_reply(body.repo, body.project_id)

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
