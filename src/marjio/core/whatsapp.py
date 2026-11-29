"""WhatsApp Business Cloud API köprüsü (ürünleşme backlog'u).

Müşteri Marjio'e WhatsApp'tan yazabilir: Meta webhook'u
`/api/whatsapp/webhook`'a düşer, mesaj arka plan işine çevrilir,
`_chat_impl` cevabı Graph API ile geri gönderilir.

Yapılandırma Ayarlar → whatsapp grubu (settings.json):
  enabled, phone_number_id, access_token, verify_token,
  app_secret (opsiyonel imza doğrulama), api_version,
  auto_reply (kapalıysa mesajlar günlüğe düşer, cevap gitmez).

Not: resmi Cloud API kullanır — müşterinin Meta Business hesabı ve
ticari numarası gerekir. Kişisel numara için Baileys/whatsapp-web.js
tarzı bir gateway ayrı adaptör olur (ileride).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
SEEN_FILE = DATA / "whatsapp_seen.json"
CHATS_FILE = DATA / "whatsapp_chats.json"
_MAX_SEEN = 2000
_lock = threading.Lock()


def _cfg(key: str, default: Any = None) -> Any:
    try:
        from marjio.core import settings as _st  # noqa: PLC0415
        return _st.get("whatsapp", key, default)
    except Exception:
        return default


def config() -> dict[str, Any]:
    return {
        "enabled": bool(_cfg("enabled", False)),
        "gateway": str(_cfg("gateway", "cloud") or "cloud"),
        "phone_number_id": str(_cfg("phone_number_id", "") or ""),
        "access_token": str(_cfg("access_token", "") or ""),
        "verify_token": str(_cfg("verify_token", "") or ""),
        "app_secret": str(_cfg("app_secret", "") or ""),
        "api_version": str(_cfg("api_version", "v21.0") or "v21.0"),
        "auto_reply": bool(_cfg("auto_reply", True)),
        "allowed_numbers": [
            "".join(ch for ch in str(n) if ch.isdigit())
            for n in (_cfg("allowed_numbers", []) or [])
            if "".join(ch for ch in str(n) if ch.isdigit())],
        "rate_limit_per_hour": int(_cfg("rate_limit_per_hour", 30)
                                   or 0),
    }


def configured() -> bool:
    c = config()
    if c["gateway"] == "baileys":
        # Kişisel numara — Meta alanları gerekmez, köprü durumu
        # wa_bridge.status() ile ayrıca raporlanır.
        return bool(c["enabled"])
    return bool(c["enabled"] and c["phone_number_id"]
                and c["access_token"] and c["verify_token"])


def status() -> dict[str, Any]:
    """Sırları ASLA döndürmez — sadece kurulum durumu."""
    c = config()
    out = {"enabled": c["enabled"], "configured": configured(),
           "gateway": c["gateway"],
           "phone_number_id": c["phone_number_id"] or None,
           "has_token": bool(c["access_token"]),
           "has_app_secret": bool(c["app_secret"]),
           "auto_reply": c["auto_reply"]}
    if c["gateway"] == "baileys":
        try:
            from marjio.core import wa_bridge  # noqa: PLC0415
            out["bridge"] = wa_bridge.status()
        except Exception:  # noqa: BLE001
            pass
    elif c["enabled"] and not c["app_secret"]:
        # app_secret yoksa verify_signature her imzayı kabul eder —
        # webhook'a sahte mesaj enjeksiyonu mümkün. verify_token
        # yalnızca GET aboneliğini korur, POST'u korumaz.
        out["warning"] = ("app_secret tanımsız — webhook imza "
                          "doğrulaması kapalı; /api/whatsapp/webhook "
                          "herkes tarafından çağrılabilir")
    return out


def verify_challenge(mode: str, token: str, challenge: str) -> str | None:
    """GET webhook doğrulaması — Meta'nın hub.challenge'ını yankılar."""
    c = config()
    if (mode == "subscribe" and c["verify_token"]
            and hmac.compare_digest(token or "", c["verify_token"])):
        return challenge
    return None


def verify_signature(raw: bytes, signature: str) -> bool:
    """X-Hub-Signature-256 doğrulaması — app_secret tanımlıysa zorunlu."""
    c = config()
    secret = c["app_secret"]
    if not secret:
        return True  # secret yoksa atla (verify_token yine de korur)
    if not signature or not signature.startswith("sha256="):
        return False
    mac = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest("sha256=" + mac, signature)


def _seen_add(mid: str) -> bool:
    """Mesaj id daha önce görüldüyse False — Meta retry'larını eler."""
    with _lock:
        try:
            d = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        except Exception:
            d = []
        if mid in d:
            return False
        d.append(mid)
        SEEN_FILE.write_text(json.dumps(d[-_MAX_SEEN:],
                                        ensure_ascii=False),
                             encoding="utf-8")
        return True


def _chat_for(sender: str) -> str:
    """Her WhatsApp numarası kendi konuşma oturumunu alır."""
    with _lock:
        try:
            d = json.loads(CHATS_FILE.read_text(encoding="utf-8"))
        except Exception:
            d = {}
        cid = d.get(sender)
        if cid:
            return cid
        from marjio.server import app as _app  # noqa: PLC0415
        c = _app.conversations.create(title=f"WhatsApp {sender}")
        d[sender] = c["id"]
        CHATS_FILE.write_text(json.dumps(d, ensure_ascii=False),
                              encoding="utf-8")
        return c["id"]


def send_text(to: str, text: str) -> dict[str, Any]:
    """Aktif gateway üzerinden metin mesajı gönderir."""
    c = config()
    if c["gateway"] == "baileys":
        try:
            from marjio.core import wa_bridge  # noqa: PLC0415
            return wa_bridge.send(to, text)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)[:200]}
    if not c["phone_number_id"] or not c["access_token"]:
        return {"ok": False, "error": "WhatsApp yapılandırılmamış"}
    url = (f"https://graph.facebook.com/{c['api_version']}/"
           f"{c['phone_number_id']}/messages")
    body = json.dumps({
        "messaging_product": "whatsapp",
        "to": to, "type": "text",
        "text": {"body": text[:4000]}}).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {c['access_token']}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return {"ok": True, "status": r.status}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300]}


def _reply_to(sender: str, text: str) -> None:
    """Arka plan işi: sohbet turu → cevabı WhatsApp'a geri gönder."""
    try:
        # Baileys'te "yazıyor…" varlığı — cloud API desteklemez.
        if config().get("gateway") == "baileys":
            try:
                from marjio.core import wa_bridge  # noqa: PLC0415
                wa_bridge.presence(sender)
            except Exception:  # noqa: BLE001
                pass
        from marjio.server import app as _app  # noqa: PLC0415
        cid = _chat_for(sender)
        body = _app.ChatIn(
            message=f"[WhatsApp {sender}] {text}",
            conversation_id=cid)
        res = _app._persist_chat(body, _app._chat_impl(body))
        reply = (res.get("reply") or "(boş yanıt)")[:4000]
        out = send_text(sender, reply)
        _app.journal.append(
            "system", f"WhatsApp → {sender}: {'iletildi' if out.get('ok') else 'HATA ' + str(out.get('error'))[:120]}",
            data={"to": sender, "ok": bool(out.get("ok"))})
    except Exception as e:  # noqa: BLE001
        try:
            from marjio.server import app as _app  # noqa: PLC0415
            _app.journal.append("system",
                                f"WhatsApp iş hatası: {e}",
                                data={"to": sender})
        except Exception:  # noqa: BLE001
            pass


_rate_hits: dict[str, list[float]] = {}
_rate_notice: dict[str, float] = {}
_gate_logged: dict[str, float] = {}


def _sender_allowed(sender: str, allowed: list[str]) -> bool:
    """Beyaz liste kontrolü — boş liste herkese açık."""
    if not allowed:
        return True
    digits = "".join(ch for ch in sender if ch.isdigit())
    return digits in set(allowed)


def _rate_ok(sender: str, limit: int) -> bool:
    """Numara başına saatlik mesaj sayacı — limit<=0 sınırsız."""
    if limit <= 0:
        return True
    now = time.time()
    hits = [t for t in _rate_hits.get(sender, []) if now - t < 3600]
    if len(hits) >= limit:
        _rate_hits[sender] = hits
        return False
    hits.append(now)
    _rate_hits[sender] = hits
    return True


def _gate_log(sender: str, reason: str) -> None:
    """Kapı logları mesaj başına journal'ı şişirmesin — 10dk'da bir."""
    now = time.time()
    if now - _gate_logged.get(sender, 0) < 600:
        return
    _gate_logged[sender] = now
    try:
        from marjio.server import app as _app  # noqa: PLC0415
        _app.journal.append(
            "system", f"WhatsApp engellendi ({reason}): {sender}",
            data={"from": sender, "reason": reason})
    except Exception:  # noqa: BLE001
        pass


def handle_text_message(sender: str, text: str, source: str = "cloud",
                        mid: str = "") -> dict[str, Any]:
    """Ortak gelen-mesaj yolu — cloud webhook ve baileys köprüsü.

    mid verilirse Meta/baileys retry dedupe'i burada da uygulanır
    (köprü tarafı ayrıca korur — çift güvence).
    """
    c = config()
    if not c["enabled"]:
        return {"ok": True, "note": "whatsapp kapalı"}
    if not _sender_allowed(sender, c["allowed_numbers"]):
        _gate_log(sender, "beyaz liste")
        return {"ok": True, "blocked": "allowed_numbers"}
    if not _rate_ok(sender, c["rate_limit_per_hour"]):
        _gate_log(sender, "rate limit")
        if c["auto_reply"] and \
                time.time() - _rate_notice.get(sender, 0) > 3600:
            _rate_notice[sender] = time.time()
            send_text(sender,
                      "⏳ Çok mesaj gönderdin — biraz bekleyip "
                      "tekrar yaz.")
        return {"ok": True, "throttled": True}
    if mid and not _seen_add(mid):
        return {"ok": True, "duplicate": True}
    text = (text or "").strip()
    if not text:
        # medya/konum vs — kısa bilgilendirme gönder
        if c["auto_reply"]:
            send_text(sender,
                      "Şu an yalnızca metin mesajları "
                      "işleyebiliyorum.")
        return {"ok": True, "nontext": True}
    if c["auto_reply"]:
        from marjio.core import jobs  # noqa: PLC0415
        jobs.start("whatsapp", f"WhatsApp {sender}",
                   _reply_to, sender, text[:2000])
        return {"ok": True, "accepted": 1}
    try:
        from marjio.server import app as _app  # noqa: PLC0415
        _app.journal.append(
            "system",
            f"WhatsApp mesajı (otomatik cevap kapalı): "
            f"{sender}: {text[:120]}",
            data={"from": sender, "source": source})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "accepted": 0}


def handle_incoming(payload: dict) -> dict[str, Any]:
    """Meta webhook gövdesini işler; metin mesajlarını kuyruğa atar.

    statuses (iletim raporları), medya ve grup mesajları atlanır.
    Hızlı 200 döndürmek için işleme arka plan thread'inde.
    """
    c = config()
    if not c["enabled"]:
        return {"ok": True, "note": "whatsapp kapalı"}
    my_pid = c["phone_number_id"]
    accepted = 0
    for entry in (payload or {}).get("entry") or []:
        for ch in (entry.get("changes") or []):
            val = ch.get("value") or {}
            if my_pid and val.get("metadata", {}).get(
                    "phone_number_id") != my_pid:
                continue
            for m in val.get("messages") or []:
                sender = str(m.get("from") or "")
                if not sender:
                    continue
                text = ""
                if m.get("type") == "text":
                    text = str((m.get("text") or {}).get("body") or "")
                r = handle_text_message(
                    sender, text, source="cloud",
                    mid=str(m.get("id") or ""))
                accepted += int(r.get("accepted") or 0)
    return {"ok": True, "accepted": accepted}
