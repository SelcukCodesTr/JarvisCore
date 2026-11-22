"""Yerleşik araç çağrısı + git checkpoint endpoint'leri.

_TOOL_MAP ve _quarantine_tool app.py'de kalır — chat akışı ve
/api/capabilities de kullanıyor.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from jarviscore.server import app as _srv

router = APIRouter()


@router.post("/api/tools/call")
def tool_call(body: _srv.ToolCallIn):
    fn = _srv._TOOL_MAP.get(body.tool)
    if not fn:
        raise HTTPException(400, f"Bilinmeyen araç: {body.tool}. "
                            f"Seçenekler: {sorted(_srv._TOOL_MAP)}")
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
