"""MCP (Model Context Protocol) endpoint'leri."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core.mcp import catalog as _mcp_catalog, \
    install_catalog as _mcp_install_catalog, \
    mcp as _mcp, stuck_analysis as _mcp_stuck
from marjio.policy.model import Action, ActionType

router = APIRouter()


@router.get("/api/mcp")
def mcp_status():
    """Kayıtlı MCP sunucuları + keşfedilen araçlar."""
    # all_tools() ölü sunucuda ~60sn/blockleyebilir — liste görünümü
    # için cache'ten oku; tam tarama açık "🔄 Yeniden Tara" ile yapılır.
    return {"servers": _mcp.status(), "tools": _mcp.cached_tools()}


@router.get("/api/mcp/analysis")
def mcp_analysis(hours: float = 72):
    """Tıkanma analizi: journal hata kümeleri + katalog önerileri."""
    return _mcp_stuck(hours)


@router.get("/api/mcp/catalog")
def mcp_catalog():
    """Onaylı kurulum kataloğu + kurulum durumu."""
    return {"items": _mcp_catalog()}


class MCPInstallIn(BaseModel):
    id: str
    vars: dict[str, str] = {}


@router.post("/api/mcp/install")
def mcp_install(body: MCPInstallIn):
    """Katalog adayını kurar — kullanıcının açık onayı bu POST'tur.
    Argümanlar _check_args hunısından geçer (v2.2.8 hijyen)."""
    try:
        res = _mcp_install_catalog(body.id, vars=body.vars)
    except KeyError:
        raise HTTPException(404, "Katalog adayı bulunamadı") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _srv.journal.append(
        "mcp",
        f"MCP kataloğundan kuruldu: {res['server']['name']}",
        data={"id": body.id, "args": res["server"].get("args"),
              "pip_installed": res.get("pip_installed")})
    res["probe"] = _mcp.probe(res["server"]["id"])
    _srv._register_mcp_tools(refresh=True)
    return res


class MCPServerIn(BaseModel):
    name: str
    command: str
    args: list[str] = []
    env: dict[str, str] = {}


@router.post("/api/mcp/servers")
def mcp_add_server(body: MCPServerIn):
    try:
        rec = _mcp.add_server(name=body.name, command=body.command,
                              args=body.args, env=body.env)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _srv.journal.append("mcp", f"MCP sunucusu eklendi: {rec['name']}")
    probe = _mcp.probe(rec["id"])
    if not probe.get("ok"):
        _srv.journal.append(
            "mcp", f"MCP sağlık kontrolü başarısız: {rec['name']}",
            data={"id": rec["id"], "error": probe.get("error")})
    return {"ok": True, "server": rec, "probe": probe}


@router.post("/api/mcp/servers/{sid}/probe")
def mcp_probe_server(sid: str):
    """Tek sunucunun sağlık kontrolü — kayıtlı ama ölü sunucuları yakalar."""
    res = _mcp.probe(sid)
    if res.get("missing"):
        raise HTTPException(404, "Sunucu bulunamadı")
    return res


@router.delete("/api/mcp/servers/{sid}")
def mcp_remove_server(sid: str):
    if not _mcp.remove_server(sid):
        raise HTTPException(404, "Sunucu bulunamadı")
    return {"ok": True}


class MCPEnableIn(BaseModel):
    enabled: bool


@router.post("/api/mcp/servers/{sid}/enable")
def mcp_enable_server(sid: str, body: MCPEnableIn):
    if not _mcp.set_enabled(sid, body.enabled):
        raise HTTPException(404, "Sunucu bulunamadı")
    probe = _mcp.probe(sid) if body.enabled else None
    _srv._register_mcp_tools(refresh=True)
    return {"ok": True, "probe": probe}


@router.post("/api/mcp/refresh")
def mcp_refresh():
    """Tüm sunucuların araç listelerini yeniden keşfeder."""
    n = _srv._register_mcp_tools(refresh=True)
    return {"ok": True, "registered": n, "tools": _mcp.all_tools()}


class MCPCallIn(BaseModel):
    server: str
    tool: str
    arguments: dict = {}


@router.post("/api/mcp/call")
def mcp_call(body: MCPCallIn):
    """Doğrudan MCP araç çağrısı (test amaçlı — politika uygulanır)."""
    action = Action(type=ActionType.RUN_COMMAND,
                    command=f"mcp:{body.server}:{body.tool}")
    d = _srv.engine.evaluate(action)
    if not d.allowed:
        raise HTTPException(403, d.reason)
    res = _mcp.call(body.server, body.tool, body.arguments)
    _srv.journal.append("tool",
                        f"MCP test çağrısı: {body.server}:{body.tool}",
                        data={"ok": res.get("ok")})
    return {"ok": res.get("ok"), "text": _srv._mcp_text(res),
            "raw": res}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
