"""Ayarlar endpoint'leri — şema + güncelleme + restart notları."""

from __future__ import annotations

import time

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
    # Politika değişiklik özeti — kullanıcının neyi açtığını/
    # kapattığını tek bakışta görmesi için her onay anahtarının
    # yeni durumu.
    if group == "policy" and applied:
        try:
            from marjio.server import modelops as _mo  # noqa: PLC0415
            for k, v in applied.items():
                at = _mo._APPROVAL_KEYS.get(k)
                if at is not None:
                    notes.append(
                        f"{k}: {'açık — onay ister' if v else 'kapalı — onaysız'}")
            if "mode" in applied:
                notes.append(
                    f"mod: {applied['mode']} — serbest'te onaylar "
                    "atlanır (finansal engel her modda korunur)")
        except Exception:  # noqa: BLE001
            pass
    _srv.journal.append("settings", f"Ayar güncellendi: {group}",
                        data={"group": group, "applied": applied,
                              "errors": res["errors"],
                              "locked": locked})
    # Otomatik kurtarma noktası — snapshot.auto_* tetikleyicileri.
    # Yalnızca applied (gerçekten değişen) anahtarlar sayılır.
    try:
        if applied:
            n_changed = sum(len(v) for v in applied.values()
                            if isinstance(v, dict)) or len(applied)
            want = (_srv.settings.get("snapshot", "auto_policy", True)
                    and group == "policy") or \
                   (_srv.settings.get("snapshot", "auto_bulk", 10) > 0
                    and n_changed >= int(_srv.settings.get(
                        "snapshot", "auto_bulk", 10) or 0))
            if want:
                from marjio.server.routes import admin as _adm  # noqa: PLC0415
                _GRP_TR = {"policy": "politika", "ui": "arayüz",
                           "system": "sistem", "night": "gece",
                           "media": "medya", "chat": "sohbet"}
                _adm._snaps.create(
                    f"oto-{_GRP_TR.get(group, group)}-"
                    f"{time.strftime('%H:%M')}",
                    _adm._capture_state())
                _srv.journal.append(
                    "system", "Otomatik snapshot alındı "
                              f"({_GRP_TR.get(group, group)}, "
                              f"{n_changed} değişiklik)",
                    data={"domain": "botlar"})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "applied": applied,
            "errors": res["errors"], "locked": locked,
            "restart_notes": notes}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
