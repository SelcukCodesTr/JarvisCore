"""Telegram bot köprüsü endpoint'leri — app.py'den ayrıştırıldı."""

from __future__ import annotations

import json
import threading
import urllib.request

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from jarviscore.core import botbridge as _bots
from jarviscore.server import app as _srv

router = APIRouter()


class BotIn(BaseModel):
    name: str = "bot"
    token: str
    chat_id: str


def _tg_send(token: str, chat_id: str, text: str) -> bool:
    """Telegram Bot API sendMessage — token path'te, secret loglanmaz."""
    try:
        body = json.dumps({"chat_id": chat_id, "text": text[:4000],
                           "disable_web_page_preview": True}).encode()
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except Exception:
        return False


@router.get("/api/bots")
def bots_list():
    return {"bots": _bots.list_bots()}


@router.post("/api/bots")
def bots_add(body: BotIn):
    res = _bots.add(body.name, body.token, body.chat_id)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error"))
    _srv.journal.append("system", f"Bot kaydedildi: {res['bot']['name']}",
                        data={"bot_id": res["bot"]["id"]})
    return res


@router.delete("/api/bots/{bot_id}")
def bots_remove(bot_id: str):
    if not _bots.remove(bot_id):
        raise HTTPException(404, "Bot kaydı yok")
    return {"ok": True}


@router.post("/api/bots/{bot_id}/toggle")
def bots_toggle(bot_id: str, enabled: bool = True):
    if not _bots.set_enabled(bot_id, enabled):
        raise HTTPException(404, "Bot kaydı yok")
    return {"ok": True}


@router.post("/api/bots/{bot_id}/test")
def bots_test(bot_id: str):
    """Kayıtlı chat_id'ye test mesajı gönderir."""
    for b in _bots._load():
        if b["id"] == bot_id:
            ok = _tg_send(b["token"], b["chat_id"],
                          "✅ Jarvis bot köprüsü çalışıyor.")
            return {"ok": ok}
    raise HTTPException(404, "Bot kaydı yok")


def _handle_text(bot: dict, upd: dict) -> None:
    """Gelen bot mesajını sohbet hattından geçirip cevabı geri gönderir.
    Hem webhook hem polling işçisi bunu kullanır."""
    token = bot["token"]
    try:
        body_in = _srv.ChatIn(message=upd["text"],
                              conversation_id=bot.get("conversation_id"))
        res = _srv._persist_chat(body_in, _srv._chat_impl(body_in))
        cid = res.get("conversation_id")
        if cid:
            _bots.set_conversation(bot["id"], cid)
        reply = res.get("reply") or "(yanıt yok)"
        _tg_send(token, upd["chat_id"], reply)
        _srv.journal.append("bot", f"Bot mesajı: {upd['text'][:80]}",
                            data={"bot": bot["name"]})
    except Exception as e:  # noqa: BLE001
        _srv.journal.append("bot", f"Bot işçisi hatası: {e}",
                            data={"bot": bot.get("name")})


@router.post("/api/bot/{token}/update")
def bot_update(token: str, body: dict):
    """Telegram webhook ucu — token URL'de sır gibi davranılır.

    Hemen 200 döner; sohbet işçi thread'de koşar, cevap Bot API ile
    chat_id'ye geri gönderilir. Yalnızca kayıtlı+enabled bot ve
    eşleşen chat_id kabul edilir. (Polling de aynı yolu kullanır —
    webhook'suz localhost'ta da çalışır.)
    """
    bot = _bots.by_token(token)
    upd = _bots.parse_update(body)
    if not bot or not bot.get("enabled") or not upd:
        return {"ok": True}
    if upd["chat_id"] != bot.get("chat_id"):
        return {"ok": True}   # yabancı chat — sessizce yut

    threading.Thread(target=_handle_text, args=(bot, upd),
                     daemon=True).start()
    return {"ok": True}


# ---------- polling işçisi (webhook'suz çalışma) -------------------------
#
# Telegram webhook'u public URL ister; JarvisCore localhost'ta çalıştığı
# için botlar getUpdates long-poll ile dinlenir. Bot başına poll_offset
# data/bots.json'da saklanır — restart'ta işlenmiş mesaj tekrar gelmez.
# Not: Telegram'da webhook tanımlıysa getUpdates 409 döner — polling
# o durumda sessizce bekler; webhook'u kaldırmak gerekir.

_POLL_STOP = threading.Event()
_POLL_THREAD: threading.Thread | None = None


def _tg_get_updates(token: str, offset: int) -> list[dict]:
    try:
        url = ("https://api.telegram.org/bot" + token +
               f"/getUpdates?offset={offset}&timeout=0&limit=20")
        with urllib.request.urlopen(url, timeout=15) as r:
            data = json.loads(r.read().decode())
        return data.get("result") or []
    except Exception:
        return []


def _poll_loop() -> None:
    while not _POLL_STOP.is_set():
        bots = [b for b in _bots._load() if b.get("enabled")]
        if not bots:
            _POLL_STOP.wait(15)
            continue
        for bot in bots:
            if _POLL_STOP.is_set():
                return
            token = bot.get("token") or ""
            if ":" not in token:
                continue
            updates = _tg_get_updates(
                token, int(bot.get("poll_offset") or 0))
            for raw in updates:
                uid = int(raw.get("update_id") or 0)
                if uid:
                    _bots.set_poll_offset(bot["id"], uid + 1)
                upd = _bots.parse_update(raw)
                if not upd or upd["chat_id"] != str(
                        bot.get("chat_id")):
                    continue
                _handle_text(bot, upd)
        _POLL_STOP.wait(4)


def _ensure_poller() -> None:
    global _POLL_THREAD
    if _POLL_THREAD is not None and _POLL_THREAD.is_alive():
        return
    _POLL_STOP.clear()
    _POLL_THREAD = threading.Thread(target=_poll_loop,
                                    daemon=True, name="bot-poller")
    _POLL_THREAD.start()


_ensure_poller()
