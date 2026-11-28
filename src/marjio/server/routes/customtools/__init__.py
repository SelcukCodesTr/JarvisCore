"""Özel araçlar endpoint'leri — kullanıcı onaylı komut şablonları."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from marjio.core import customtools

router = APIRouter()


@router.get("/api/custom-tools")
def custom_tools_list():
    return {"items": customtools.list_tools()}


@router.post("/api/custom-tools")
def custom_tools_add(body: dict):
    res = customtools.add(body.get("name", ""), body.get("command", ""),
                          description=body.get("description", ""))
    if not res.get("ok"):
        raise HTTPException(400, res.get("error"))
    _srv.journal.append("system",
                        f"Özel araç eklendi: {res['tool']['name']}",
                        data={"tool_id": res["tool"]["id"]})
    return res


@router.post("/api/custom-tools/{tid}/toggle")
def custom_tools_toggle(tid: str, body: dict):
    t = customtools.set_enabled(tid, bool(body.get("enabled", True)))
    if not t:
        raise HTTPException(404, "Araç yok")
    return {"ok": True, "tool": t}


@router.delete("/api/custom-tools/{tid}")
def custom_tools_delete(tid: str):
    if not customtools.remove(tid):
        raise HTTPException(404, "Araç yok")
    _srv.journal.append("system", f"Özel araç silindi: {tid}")
    return {"ok": True}


@router.post("/api/custom-tools/{tid}/run")
def custom_tools_run(tid: str, body: dict):
    """Özel aracı çalıştırır — her zaman policy kapısından geçer."""
    t = customtools.get(tid)
    if not t:
        raise HTTPException(404, "Araç yok")
    if not t.get("enabled"):
        raise HTTPException(400, "Araç devre dışı")
    cmd = customtools.render(t["command"], str(body.get("args", "")))
    res = _srv.tools.run_command(cmd, cwd=body.get("cwd"),
                                 timeout=int(body.get("timeout", 60)),
                                 approved=bool(body.get("approved", False)))
    return res.to_dict()

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
