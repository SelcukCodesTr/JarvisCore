"""WhatsApp Business Cloud API webhook + durum endpoint'leri.

- GET  /api/whatsapp/webhook  → Meta doğrulaması (hub.challenge)
- POST /api/whatsapp/webhook  → gelen mesajlar (imza doğrulamalı)
- GET  /api/whatsapp/status   → kurulum durumu (sır YOK)
- POST /api/whatsapp/test     → {to, text} ile test mesajı gönder

Yapılandırma Ayarlar → whatsapp (settings.json). İşleme
core/whatsapp.py'de; cevaplar arka plan job'unda _chat_impl'den.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from marjio.core import whatsapp as _wa

router = APIRouter()


@router.get("/api/whatsapp/status")
def wa_status():
    return _wa.status()


@router.get("/api/whatsapp/webhook")
def wa_verify(request: Request):
    q = request.query_params
    ch = _wa.verify_challenge(
        q.get("hub.mode", ""), q.get("hub.verify_token", ""),
        q.get("hub.challenge", ""))
    if ch is None:
        raise HTTPException(403, "Doğrulama başarısız")
    return PlainTextResponse(ch)


@router.post("/api/whatsapp/webhook")
async def wa_incoming(request: Request):
    raw = await request.body()
    if not _wa.verify_signature(
            raw, request.headers.get("x-hub-signature-256", "")):
        raise HTTPException(403, "İmza doğrulaması başarısız")
    try:
        payload = json.loads(raw or b"{}")
    except Exception:
        raise HTTPException(400, "Geçersiz JSON")
    return _wa.handle_incoming(payload)


class WaTestIn(BaseModel):
    to: str
    text: str = "Marjio test mesajı ✅"


@router.post("/api/whatsapp/test")
def wa_test(body: WaTestIn):
    to = "".join(ch for ch in (body.to or "") if ch.isdigit())
    if not to:
        raise HTTPException(400, "Geçerli bir telefon numarası gerekli")
    if not _wa.config()["phone_number_id"]:
        raise HTTPException(400, "Önce Ayarlar → WhatsApp'ı doldur")
    res = _wa.send_text(to, body.text or "Marjio test")
    if not res.get("ok"):
        raise HTTPException(502, f"Gönderilemedi: {res.get('error')}")
    return {"ok": True, "to": to}
