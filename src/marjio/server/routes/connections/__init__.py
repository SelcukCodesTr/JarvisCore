"""Hesap bağlantıları endpoint'leri — Gmail, GitHub, OpenAI vb.

Token'lar data/connections.json'da; public görünüme ve journal'a
asla yazılmaz. Doğrulama gerçek API/servis çağrısı yapar.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core.connections import SERVICES

router = APIRouter()


class ConnIn(BaseModel):
    fields: dict[str, Any] = {}


@router.get("/api/connections")
def connections_status():
    """Servis kayıt defteri + kayıtlı (token'sız) hesaplar."""
    services = []
    for sid, spec in SERVICES.items():
        services.append({
            "id": sid, "name": spec["name"], "icon": spec["icon"],
            "oauth": bool(spec.get("oauth")),
            "desc": spec["desc"], "guide": spec.get("guide") or [],
            "fields": [{k: f[k] for k in
                        ("key", "label", "secret", "required",
                         "placeholder") if k in f}
                       for f in spec.get("fields", [])],
            "configured": _srv.connections.configured(sid),
        })
    return {"services": services,
            "accounts": _srv.connections.public_view()}


@router.post("/api/connections/{service}")
def connections_save(service: str, body: ConnIn):
    fields = {k: v for k, v in (body.fields or {}).items()
              if v not in (None, "")}
    if not fields:
        raise HTTPException(400, "Boş alan seti")
    try:
        saved = _srv.connections.save(service, **fields)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _srv.journal.append("system",
                        f"Hesap bağlantısı güncellendi: {service}",
                        data={"service": service,
                              "fields": sorted(saved.keys())})
    return {"ok": True, "service": service,
            "configured": _srv.connections.configured(service)}


@router.delete("/api/connections/{service}")
def connections_remove(service: str):
    ok = _srv.connections.remove(service)
    if ok:
        _srv.journal.append("system",
                            f"Hesap bağlantısı kaldırıldı: {service}",
                            data={"service": service})
    return {"ok": ok}


@router.post("/api/connections/{service}/verify")
def connections_verify(service: str):
    ok, detail = _srv.connections.verify(service)
    _srv.journal.append("system",
                        f"Bağlantı doğrulandı: {service} → "
                        f"{'OK' if ok else 'HATA'} {detail[:100]}",
                        data={"service": service, "ok": ok})
    return {"ok": ok, "detail": detail}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
