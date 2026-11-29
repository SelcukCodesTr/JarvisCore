"""Ayarlar endpoint'leri — şema + güncelleme + restart notları."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException


router = APIRouter()


@router.get("/api/settings")
def get_settings():
    return {"values": _srv.settings.all(), "schema": _srv.settings.schema()}


@router.put("/api/settings/{group}")
def put_settings(group: str, body: dict):
    # Seviye kilitli kişiselleştirme ayarları (character.FEATURE_UNLOCKS):
    # özel değer min seviyenin altındaysa anahtar elenir; hepsi elenirse 403.
    # Varsayılan değere eşit gelen anahtarlar herkese açık kalır.
    from marjio.core import character as _ch  # noqa: PLC0415
    from marjio.core.settings import SCHEMA  # noqa: PLC0415
    lvl = int(_ch.level_info().get("level_idx") or 0)
    specs = SCHEMA.get(group, {})
    allowed: dict = {}
    locked: dict[str, str] = {}
    for k, v in (body or {}).items():
        spec = specs.get(k)
        need = (_ch.feature_gate(f"{group}.{k}", v, level_idx=lvl,
                                 default=spec.default)
                if spec is not None else None)
        if need:
            locked[k] = f"{need} seviyesinde açılır"
        else:
            allowed[k] = v
    if locked and not allowed:
        raise HTTPException(403, {"errors": locked})
    res = (_srv.settings.update(group, allowed) if allowed
           else {"applied": {}, "errors": {}})
    applied = res.get("applied", {})
    if not applied and res["errors"]:
        raise HTTPException(400, {"errors": res["errors"]})
    notes = _srv._apply_settings(group, applied) if applied else []
    _srv.journal.append("settings", f"Ayar güncellendi: {group}",
                        data={"group": group, "applied": applied,
                              "errors": res["errors"],
                              "locked": locked})
    return {"ok": True, "applied": applied,
            "errors": res["errors"], "locked": locked,
            "restart_notes": notes}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
