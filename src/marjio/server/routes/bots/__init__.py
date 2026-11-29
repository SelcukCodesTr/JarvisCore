"""Telegram bot köprüsü endpoint'leri — app.py'den ayrıştırıldı."""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core import botbridge as _bots

router = APIRouter()


class BotIn(BaseModel):
    name: str = "bot"
    token: str
    chat_id: str


def _tg_api(token: str, method: str, **params) -> dict | None:
    """Telegram Bot API çağrısı — token path'te, secret loglanmaz."""
    try:
        body = json.dumps(params, ensure_ascii=False).encode()
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/{method}",
            data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def _tg_send(token: str, chat_id: str, text: str,
             reply_markup: dict | None = None) -> bool:
    """sendMessage — 4000 karakter üstü cevaplar parçalara bölünür."""
    ok = True
    for i in range(0, len(text), 4000) or [""]:
        chunk = text[i:i + 4000]
        params = {"chat_id": chat_id, "text": chunk,
                  "disable_web_page_preview": True}
        if reply_markup and i == 0:
            params["reply_markup"] = reply_markup
        res = _tg_api(token, "sendMessage", **params)
        ok = ok and bool(res and res.get("ok"))
    return ok


def _tg_answer_cb(token: str, cb_id: str, text: str = "") -> None:
    """answerCallbackQuery — butonun yükleniyor animasyonunu kapatır."""
    _tg_api(token, "answerCallbackQuery", callback_query_id=cb_id,
            text=(text or "")[:190])


def _tg_typing(token: str, chat_id: str) -> None:
    _tg_api(token, "sendChatAction", chat_id=chat_id, action="typing")


def _tg_voice_to_text(bot: dict, file_id: str) -> str | None:
    """Telegram sesli notunu indirip Whisper ile metne çevirir."""
    token = bot["token"]
    info = _tg_api(token, "getFile", file_id=file_id)
    fpath = ((info or {}).get("result") or {}).get("file_path")
    if not fpath:
        return None
    try:
        url = f"https://api.telegram.org/file/bot{token}/{fpath}"
        import tempfile
        with urllib.request.urlopen(url, timeout=30) as r:
            data = r.read()
        suffix = ".ogg" if fpath.endswith(".ogg") else ".oga"
        with tempfile.NamedTemporaryFile(
                suffix=suffix, delete=False) as f:
            f.write(data)
            tmp = f.name
        try:
            res = _srv.media.transcribe(tmp)
            text = str((res or {}).get("text")
                       or (res or {}).get("transcript") or "").strip()
            return text or None
        finally:
            try:
                Path(tmp).unlink(missing_ok=True)
            except OSError:
                pass
    except Exception:
        return None


# ---------- sağlık telemetrisi -------------------------------------------
#
# Poller/webhook sessiz çalışır — kullanıcı botun "canlı" olup
# olmadığını göremezdi (Telegram'da webhook tanımlıysa getUpdates 409
# ile sessizce boş döner). Burada poll durumu, son aktivite ve son
# hata izlenir; /api/bots/status panel rozeti için okunur.

_BOT_STATS: dict[str, dict] = {}


def _stat(bot_id: str) -> dict:
    return _BOT_STATS.setdefault(
        bot_id, {"last_poll": 0.0, "last_update": 0.0,
                 "updates": 0, "last_error": "", "mode": ""})


@router.get("/api/bots/status")
def bots_status():
    """Poller + bot başına sağlık özeti (panel rozeti)."""
    import time as _t
    bots = []
    for b in _bots.list_bots():
        st = _stat(b["id"])
        bots.append({
            "id": b["id"], "name": b["name"], "enabled": b.get("enabled"),
            "chats": len(_bots.chats(b)),
            "last_poll": st["last_poll"], "last_update": st["last_update"],
            "updates": st["updates"], "last_error": st["last_error"],
            "mode": st["mode"],
            "poller_alive": bool(_POLL_THREAD and _POLL_THREAD.is_alive()),
            "now": _t.time()})
    return {"bots": bots,
            "poller_alive": bool(_POLL_THREAD and _POLL_THREAD.is_alive())}


@router.post("/api/bots/{bot_id}/reset-chat")
def bots_reset_chat(bot_id: str, chat_id: str = ""):
    """Belirli bir sohbetin konuşma bağlamını sıfırlar (/yeni eşdeğeri).
    chat_id boşsa birincil sohbet sıfırlanır."""
    target = chat_id or None
    _bots.set_conversation(bot_id, None, target)
    _srv.journal.append("bot", "Bot sohbeti sıfırlandı",
                        data={"bot_id": bot_id, "chat_id": chat_id,
                              "domain": "botlar"})
    return {"ok": True}


@router.get("/api/bots")
def bots_list():
    return {"bots": _bots.list_bots()}


@router.post("/api/bots")
def bots_add(body: BotIn):
    res = _bots.add(body.name, body.token, body.chat_id)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error"))
    _srv.journal.append("system", f"Bot kaydedildi: {res['bot']['name']}",
                        data={"bot_id": res["bot"]["id"],
                              "domain": "botlar"})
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


class BotChatIn(BaseModel):
    chat_id: str


@router.post("/api/bots/{bot_id}/chats")
def bots_add_chat(bot_id: str, body: BotChatIn):
    """İkinci cihaz/grup chat_id'sini whitelist'e ekler."""
    if not _bots.add_chat(bot_id, body.chat_id):
        raise HTTPException(400, "chat_id eklenemedi")
    _srv.journal.append("system",
                        f"Bot chat_id eklendi: {body.chat_id}",
                        data={"bot_id": bot_id, "domain": "botlar"})
    return {"ok": True, "chat_ids": _bots.chats(
        next(b for b in _bots._load() if b["id"] == bot_id))}


@router.delete("/api/bots/{bot_id}/chats/{chat_id}")
def bots_remove_chat(bot_id: str, chat_id: str):
    if not _bots.remove_chat(bot_id, chat_id):
        raise HTTPException(400, "chat_id çıkarılamadı (yok veya son kayıt)")
    return {"ok": True}


@router.post("/api/bots/{bot_id}/test")
def bots_test(bot_id: str, summary: bool = False):
    """Tüm kayıtlı chat_id'lere test mesajı gönderir.
    summary=true → genel metin yerine /durum benzeri sistem özeti."""
    for b in _bots._load():
        if b["id"] == bot_id:
            ids = _bots.chats(b)
            text = (_bot_status(b) if summary
                    else "✅ Marjio bot köprüsü çalışıyor.")
            ok = all(_tg_send(b["token"], cid, text) for cid in ids)
            return {"ok": ok, "chats": len(ids)}
    raise HTTPException(404, "Bot kaydı yok")


_BOT_COMMANDS = {
    "start": ("👋 Marjio botu hazır. Metin yaz, sesli not gönder "
              "veya komut kullan:\n\n"
              "/yardim — komut listesi\n"
              "/durum — sistem özeti\n"
              "/iptal — bekleyen onayları reddet\n"
              "/yeni — yeni sohbet başlat"),
    "yardim": ("Komutlar:\n"
               "/start — karşılama\n"
               "/durum — model + onay + sistem özeti\n"
               "/iptal — bekleyen onayları reddet\n"
               "/yeni — yeni sohbet\n"
               "Onay bekleyen işlemler için butonlu kart gelir — "
               "✅/❌ ile tek tek veya tümünü onaylayabilirsin.\n"
               "Bunların dışında her metin sohbete gider; sesli not "
               " Whisper ile yazıya çevrilir."),
}


def _bot_status(bot: dict) -> str:
    model = "yüklü değil"
    try:
        rec = _srv._active_model(prefer_chat=True)
        model = rec.name if rec else "seçili model yok"
    except Exception:
        pass
    pend = len(getattr(_srv, "_pending_tools", []) or [])
    return (f"📊 Durum\nModel: {model}\nOnay bekleyen: {pend}\n"
            f"Bot: {bot.get('name')}")


def _handle_command(bot: dict, upd: dict, text: str) -> bool:
    """Bot komutlarını sohbete düşürmeden yakalar; True = işlendi."""
    cmd = text.split()[0].lstrip("/").split("@")[0].lower()
    token, chat_id = bot["token"], upd["chat_id"]
    if cmd == "iptal":
        try:
            _srv._reject_pending()
            _tg_send(token, chat_id, "🗑 Bekleyen onaylar reddedildi.")
        except Exception:
            _tg_send(token, chat_id, "Onay kuyruğu okunamadı.")
        return True
    if cmd == "yeni":
        _bots.set_conversation(bot["id"], None, upd["chat_id"])
        _tg_send(token, chat_id, "🆕 Yeni sohbet başlatıldı.")
        return True
    if cmd == "durum":
        _tg_send(token, chat_id, _bot_status(bot))
        return True
    if cmd in _BOT_COMMANDS:
        _tg_send(token, chat_id, _BOT_COMMANDS[cmd])
        return True
    return False


# Yabancı chat bilgilendirmesi — aynı chat'e 6 saatte bir, chat_id'yi
# kullanıcıya geri bildirir (ekleme yine uygulamadan onaylı).
_UNKNOWN_CHAT_LAST: dict[str, float] = {}
_UNKNOWN_CHAT_GAP_S = 6 * 3600


def _unknown_chat_notice(bot: dict, chat_id: str) -> None:
    import time as _t
    key = f"{bot.get('id')}:{chat_id}"
    now = _t.time()
    if now - _UNKNOWN_CHAT_LAST.get(key, 0) < _UNKNOWN_CHAT_GAP_S:
        return
    _UNKNOWN_CHAT_LAST[key] = now
    try:
        _tg_send(bot["token"], chat_id,
                 "🔒 Bu bot yalnızca kayıtlı sohbetlere yanıt verir.\n"
                 f"Bu sohbeti eklemek için: Marjio → Botlar → "
                 f"{bot.get('name')} → chat_id olarak "
                 f"`{chat_id}` ekleyin.")
    except Exception:
        pass


# ---------- inline onay butonları (2.3.0) ---------------------------------
#
# Onay bekleyen işlem çıkınca sohbete butonlu kart gönderilir.
# callback_data: "ay:{idx}:{h4}" onayla, "an:{idx}:{h4}" reddet,
# "ay:all"/"an:all" tümü. {h4} = özet parmak izi — kuyruk değiştiyse
# bayat buton yanlış işleme basmasın diye doğrulanır.

_PCARD_LAST: dict[tuple, float] = {}
_PCARD_GAP_S = 120


def _fp_pending(item: dict) -> str:
    import hashlib
    keys = ("kind", "tool", "platform", "desc", "reason", "risk")
    raw = "|".join(str(item.get(k) or "") for k in keys)
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:4]


def _maybe_send_pending_card(bot: dict, chat_id: str) -> None:
    """Bekleyen onay varsa (2 dk'da bir hatırlatarak) butonlu kart."""
    try:
        summ = _srv._pending_summary()
    except Exception:
        return
    if not summ:
        return
    key = (bot.get("id"), str(chat_id))
    import time as _t
    now = _t.time()
    if now - _PCARD_LAST.get(key, 0.0) < _PCARD_GAP_S:
        return
    _PCARD_LAST[key] = now
    lines = ["⏳ Onay bekleyen işlemler:"]
    kb = []
    for i, it in enumerate(summ[:5]):
        desc = str(it.get("desc") or "?")[:120]
        lines.append(f"{i + 1}. {desc}")
        reason = str(it.get("reason") or "")[:120]
        if reason:
            lines.append(f"   ↳ {reason}")
        h = _fp_pending(it)
        kb.append([{"text": f"✅ {i + 1}", "callback_data": f"ay:{i}:{h}"},
                   {"text": f"❌ {i + 1}", "callback_data": f"an:{i}:{h}"}])
    if len(summ) > 5:
        lines.append(f"… +{len(summ) - 5} işlem daha")
    kb.append([{"text": "✅ Tümünü Onayla", "callback_data": "ay:all"},
               {"text": "❌ Tümünü Reddet", "callback_data": "an:all"}])
    try:
        _tg_send(bot["token"], chat_id, "\n".join(lines)[:3900],
                 reply_markup={"inline_keyboard": kb})
    except Exception:
        pass


def _handle_callback(bot: dict, upd: dict) -> None:
    """Inline buton dokunuşu — onay/redi kuyruğa uygular."""
    import re as _re
    cb = upd.get("callback") or {}
    token, chat_id = bot["token"], upd["chat_id"]
    cb_id, data = cb.get("id"), cb.get("data") or ""

    def _ans(t: str = "") -> None:
        _tg_answer_cb(token, cb_id, t)

    try:
        if data in ("ay:all", "an:all"):
            approve = data == "ay:all"
            out = (_srv._approve_pending() if approve
                   else _srv._reject_pending())
            _ans("Onaylandı" if approve else "Reddedildi")
            _tg_send(token, chat_id, str(out)[:3900])
            _srv.journal.append("bot",
                                f"Telegram {'onay' if approve else 'red'}: "
                                f"tümü", data={"bot": bot.get("name")})
            return
        m = _re.fullmatch(r"a([yn]):(\d+):([0-9a-f]{4})", data)
        if not m:
            _ans("Bilinmeyen komut")
            return
        yn, idx, h = m.group(1), int(m.group(2)), m.group(3)
        summ = _srv._pending_summary()
        if not (0 <= idx < len(summ)) or _fp_pending(summ[idx]) != h:
            _ans("İşlem listesi değişti — /durum ile güncel duruma bak")
            return
        kw = _srv._pending_pop(idx)
        if kw is None:
            _ans("İşlem artık yok")
            return
        if yn == "y":
            try:
                line = _srv._exec_pending_kw(kw)
            except Exception as e:  # noqa: BLE001
                line = f"⚠ İşlem hatası: {e}"
        else:
            line = "İşlem reddedildi."
        _ans("Tamam")
        _tg_send(token, chat_id,
                 f"{line}\n(Kalan onay: {len(_srv._pending_tools)})")
        _srv.journal.append("bot",
                            f"Telegram {'onay' if yn == 'y' else 'red'}: "
                            f"#{idx}", data={"bot": bot.get("name")})
    except Exception as e:  # noqa: BLE001
        _srv.journal.append("bot", f"Callback hatası: {e}",
                            data={"bot": bot.get("name")})
        try:
            _ans("Hata oluştu")
        except Exception:
            pass


def _handle_text(bot: dict, upd: dict) -> None:
    """Gelen bot mesajını (metin/sesli) sohbet hattından geçirip cevabı
    geri gönderir. Her chat_id'nin kendi konuşma bağlamı vardır."""
    token = bot["token"]
    _tg_typing(token, upd["chat_id"])
    try:
        text = upd.get("text") or ""
        if text.startswith("/") and _handle_command(bot, upd, text):
            return
        if upd.get("voice"):
            text = _tg_voice_to_text(bot, upd["voice"]) or ""
            if not text:
                _tg_send(token, upd["chat_id"],
                         "🎙 Ses anlaşılamadı — tekrar deneyin "
                         "veya yazıyla gönderin.")
                return
            _tg_typing(token, upd["chat_id"])
        body_in = _srv.ChatIn(
            message=text,
            conversation_id=_bots.conversation_for(bot, upd["chat_id"]))
        res = _srv._persist_chat(body_in, _srv._chat_impl(body_in))
        cid = res.get("conversation_id")
        if cid:
            _bots.set_conversation(bot["id"], cid, upd["chat_id"])
        reply = res.get("reply") or "(yanıt yok)"
        _tg_send(token, upd["chat_id"], reply)
        _maybe_send_pending_card(bot, upd["chat_id"])
        _srv.journal.append("bot",
                            f"Bot mesajı: {text[:80]}",
                            data={"bot": bot["name"]})
    except Exception as e:  # noqa: BLE001
        _srv.journal.append("bot", f"Bot işçisi hatası: {e}",
                            data={"bot": bot.get("name")})
        try:
            _tg_send(token, upd["chat_id"],
                     f"⚠️ Bot hatası: {str(e)[:300]}")
        except Exception:
            pass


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
    import time as _t
    st = _stat(bot["id"])
    st["last_update"] = _t.time()
    st["updates"] += 1
    st["mode"] = "webhook"
    st["last_error"] = ""
    if not _bots.chat_allowed(bot, upd["chat_id"]):
        _unknown_chat_notice(bot, upd["chat_id"])
        return {"ok": True}

    if upd.get("callback"):
        threading.Thread(target=_handle_callback, args=(bot, upd),
                         daemon=True).start()
        return {"ok": True}
    threading.Thread(target=_handle_text, args=(bot, upd),
                     daemon=True).start()
    return {"ok": True}


# ---------- polling işçisi (webhook'suz çalışma) -------------------------
#
# Telegram webhook'u public URL ister; Marjio localhost'ta çalıştığı
# için botlar getUpdates long-poll ile dinlenir. Bot başına poll_offset
# data/bots.json'da saklanır — restart'ta işlenmiş mesaj tekrar gelmez.
# Not: Telegram'da webhook tanımlıysa getUpdates 409 döner — polling
# o durumda sessizce bekler; webhook'u kaldırmak gerekir.

_POLL_STOP = threading.Event()
_POLL_THREAD: threading.Thread | None = None


def _tg_get_updates(token: str, offset: int) -> tuple[list[dict], str]:
    """(güncellemeler, hata) — 409 webhook çakışması ayrı raporlanır,
    yoksa 'bot ölü' ile 'webhook tanımlı' ayırt edilemezdi."""
    try:
        url = ("https://api.telegram.org/bot" + token +
               f"/getUpdates?offset={offset}&timeout=0&limit=20")
        with urllib.request.urlopen(url, timeout=15) as r:
            data = json.loads(r.read().decode())
        return data.get("result") or [], ""
    except urllib.error.HTTPError as e:
        if e.code == 409:
            return [], "webhook tanımlı — Telegram'da deleteWebhook gerekir"
        return [], f"HTTP {e.code}"
    except Exception as e:
        return [], str(e)[:120]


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
            updates, err = _tg_get_updates(
                token, int(bot.get("poll_offset") or 0))
            st = _stat(bot["id"])
            import time as _t
            st["last_poll"] = _t.time()
            st["mode"] = "polling"
            if err:
                st["last_error"] = err
            for raw in updates:
                uid = int(raw.get("update_id") or 0)
                if uid:
                    _bots.set_poll_offset(bot["id"], uid + 1)
                upd = _bots.parse_update(raw)
                if not upd:
                    continue
                st["last_update"] = _t.time()
                st["updates"] += 1
                st["last_error"] = ""
                if not _bots.chat_allowed(bot, upd["chat_id"]):
                    _unknown_chat_notice(bot, upd["chat_id"])
                    continue
                if upd.get("callback"):
                    _handle_callback(bot, upd)
                else:
                    _handle_text(bot, upd)
        _POLL_STOP.wait(4)


def _ensure_poller() -> None:
    global _POLL_THREAD
    # pytest altında poller çalışmasın — getUpdates offset'i ilerletip
    # kullanıcının Telegram mesajlarını test sürecinde tüketirdi.
    if "pytest" in sys.modules:
        return
    if _POLL_THREAD is not None and _POLL_THREAD.is_alive():
        return
    _POLL_STOP.clear()
    _POLL_THREAD = threading.Thread(target=_poll_loop,
                                    daemon=True, name="bot-poller")
    _POLL_THREAD.start()


_ensure_poller()

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
