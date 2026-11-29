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
def wa_status(request: Request):
    st = _wa.status()
    # Cloud gateway'de Meta dashboard'a girilecek webhook adresi —
    # host başlığından türetilir (reverse proxy arkasında da doğru).
    st["webhook_url"] = (str(request.base_url).rstrip("/")
                         + "/api/whatsapp/webhook")
    return st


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
    if not _wa.config()["enabled"]:
        raise HTTPException(400, "Önce WhatsApp köprüsünü aç")
    res = _wa.send_text(to, body.text or "Marjio test")
    if not res.get("ok"):
        raise HTTPException(502, f"Gönderilemedi: {res.get('error')}")
    return {"ok": True, "to": to}


# --- baileys köprüsü (kişisel numara) ---------------------------------------

@router.post("/api/whatsapp/bridge/start")
def wa_bridge_start():
    from marjio.core import wa_bridge  # noqa: PLC0415
    res = wa_bridge.start()
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "başlatılamadı"))
    return res


@router.post("/api/whatsapp/bridge/stop")
def wa_bridge_stop():
    from marjio.core import wa_bridge  # noqa: PLC0415
    return wa_bridge.stop()


@router.post("/api/whatsapp/bridge/logout")
def wa_bridge_logout():
    """Oturumu sıfırlar — yeniden QR eşleştirmesi gerekir."""
    from marjio.core import wa_bridge  # noqa: PLC0415
    return wa_bridge.logout()


@router.get("/api/whatsapp/bridge/qr")
def wa_bridge_qr():
    """Güncel QR verisi (yoksa boş) — UI'da render edilir."""
    from marjio.core import wa_bridge  # noqa: PLC0415
    st = wa_bridge.status()
    return {"qr": st.get("qr") or "", "connected": st.get("connected"),
            "phone": st.get("phone") or "",
            "running": st.get("running"),
            "node_ok": st.get("node_ok"),
            "bridge_installed": st.get("bridge_installed"),
            "last_error": st.get("last_error") or ""}


@router.get("/api/whatsapp/bridge/qr.png")
def wa_bridge_qr_png():
    """QR'ı PNG olarak döner — tarayıcı <img> ile gösterir."""
    import io  # noqa: PLC0415
    from fastapi.responses import Response  # noqa: PLC0415
    from marjio.core import wa_bridge  # noqa: PLC0415
    qr = (wa_bridge.status().get("qr") or "").strip()
    if not qr:
        raise HTTPException(404, "QR yok — köprü çalışıyor mu?")
    try:
        import qrcode  # noqa: PLC0415
        img = qrcode.make(qr, box_size=8, border=2)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(buf.getvalue(), media_type="image/png")
    except ImportError:
        raise HTTPException(503, "qrcode paketi yok: pip install qrcode")
