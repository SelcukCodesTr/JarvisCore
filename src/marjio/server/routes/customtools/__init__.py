"""Özel araçlar endpoint'leri — kullanıcı onaylı komut şablonları."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from marjio.core import customtools
from marjio.policy.model import Action, ActionType
from marjio.server import approval_tokens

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
    _srv.journal.append("customtool",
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
    _srv.journal.append("customtool", f"Özel araç silindi: {tid}")
    return {"ok": True}


def _run_payload(tid: str, cmd: str) -> dict:
    return {"custom_tool": tid, "command": cmd}


@router.post("/api/custom-tools/{tid}/approve")
def custom_tools_approve(tid: str, body: dict):
    """Onay kararı + tek kullanımlık jeton — /api/tools/approve'un
    custom-tool karşılığı. Komutu ÇALIŞTIRMAZ; yalnızca politikayı
    değerlendirip gerekiyorsa jeton üretir."""
    t = customtools.get(tid)
    if not t:
        raise HTTPException(404, "Araç yok")
    if not t.get("enabled"):
        raise HTTPException(400, "Araç devre dışı")
    cmd = customtools.render(t["command"], str(body.get("args", "")))
    action = Action(type=ActionType.RUN_COMMAND, command=cmd,
                    approved=False)
    d = _srv.engine.evaluate(action)
    _srv.journal.append(
        "policy_decision", f"custom:{t.get('name', tid)}",
        data={"tool": "custom_tool", "target": cmd,
              "decision": d.to_dict()})
    if not d.requires_approval:
        return {"ok": True, "approval_token": None,
                "note": "onay gerekmiyor — doğrudan çalıştırılabilir"}
    if not d.allowed:
        raise HTTPException(403, d.reason)
    return {"ok": True,
            "approval_token": approval_tokens.issue(
                _run_payload(tid, cmd))}


@router.post("/api/custom-tools/{tid}/expect")
def custom_tools_expect(tid: str, body: dict):
    """Test beklentisi regex'i — 'test et' çıktısı buna göre ✓/✗."""
    t = customtools.set_expect(tid, str(body.get("expect", "")))
    if not t:
        raise HTTPException(404, "Araç yok")
    _srv.journal.append("customtool",
                        f"Test beklentisi güncellendi: {t.get('name', tid)}",
                        data={"tool_id": tid})
    return {"ok": True, "tool": t}


@router.post("/api/custom-tools/{tid}/run")
def custom_tools_run(tid: str, body: dict):
    """Özel aracı çalıştırır — her zaman policy kapısından geçer.

    ``approved=true`` yalnızca /approve'dan alınan tek kullanımlık
    jetonla kabul edilir; istemci bayrağı tek başına yetmez
    (/api/tools/call ile aynı model)."""
    t = customtools.get(tid)
    if not t:
        raise HTTPException(404, "Araç yok")
    if not t.get("enabled"):
        raise HTTPException(400, "Araç devre dışı")
    cmd = customtools.render(t["command"], str(body.get("args", "")))
    approved = bool(body.get("approved"))
    if approved and not approval_tokens.consume(
            body.get("approval_token"), _run_payload(tid, cmd)):
        approved = False
    res = _srv.tools.run_command(cmd, cwd=body.get("cwd"),
                                 timeout=int(body.get("timeout", 60)),
                                 approved=approved)
    return res.to_dict()

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
