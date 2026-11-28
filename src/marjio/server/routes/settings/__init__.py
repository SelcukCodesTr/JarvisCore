"""Ayarlar endpoint'leri — şema + güncelleme + restart notları."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException


router = APIRouter()


@router.get("/api/settings")
def get_settings():
    return {"values": _srv.settings.all(), "schema": _srv.settings.schema()}


@router.put("/api/settings/{group}")
def put_settings(group: str, body: dict):
    res = _srv.settings.update(group, body)
    applied = res.get("applied", {})
    if not applied and res["errors"]:
        raise HTTPException(400, {"errors": res["errors"]})
    notes = _srv._apply_settings(group, applied) if applied else []
    _srv.journal.append("settings", f"Ayar güncellendi: {group}",
                        data={"applied": applied, "errors": res["errors"]})
    return {"ok": True, "applied": applied,
            "errors": res["errors"], "restart_notes": notes}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
