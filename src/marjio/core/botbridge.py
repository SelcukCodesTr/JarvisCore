"""Bot köprüsü — Telegram webhook mesajlarını sohbet hattına bağlar.

Kayıtlar `data/bots.json`'da tutulur: {id, name, token, chat_id,
enabled, created}. Token path'te taşınır (`/api/bot/<token>/update`)
— Telegram webhook URL'si bu şekilde kurulur. Mesaj yalnızca
kayıtlı chat_id'den kabul edilir (başkası yazarsa yok sayılır).
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import time
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Any

DATA_PATH = Path(__file__).resolve().parents[3] / "data" / "bots.json"

_store: list[dict[str, Any]] | None = None
_DPAPI_PREFIX = "dpapi:"
_DPAPI_ENTROPY = b"marjio-botbridge-v1"


# ── Windows DPAPI (CryptProtectData) — token diskte şifreli durur ──
# Aynı Windows kullanıcısı + makine dışında çözülemez; uygulama
# içinde _store her zaman düz metindir, şifreleme yalnızca dosya
# sınırında uygulanır. Windows dışı/başarısızlıkta düz metne düşer.

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(len(data),
                      ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    return blob, buf


def _dpapi_crypt(data: bytes, *, protect: bool) -> bytes | None:
    """DPAPI koruma/çözme; Windows değilse veya hata → None."""
    if os.name != "nt" or not data:
        return None
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        kernel32.LocalFree.restype = wintypes.HLOCAL
        in_blob, in_buf = _blob(data)
        ent_blob, ent_buf = _blob(_DPAPI_ENTROPY)
        out_blob = _DATA_BLOB()
        # CryptProtectData ve CryptUnprotectData aynı 7 parametreli
        # imzayı paylaşır: (in, descr, entropy, reserved, prompt,
        # flags, out).
        fn = (crypt32.CryptProtectData if protect
              else crypt32.CryptUnprotectData)
        fn.argtypes = [ctypes.POINTER(_DATA_BLOB), wintypes.LPWSTR,
                       ctypes.POINTER(_DATA_BLOB), wintypes.LPVOID,
                       wintypes.LPVOID, wintypes.DWORD,
                       ctypes.POINTER(_DATA_BLOB)]
        fn.restype = wintypes.BOOL
        ok = fn(ctypes.byref(in_blob), None, ctypes.byref(ent_blob),
                None, None, 0, ctypes.byref(out_blob))
        if not ok:
            return None
        try:
            raw = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)
        return raw
    except Exception:  # noqa: BLE001 — DPAPI her zaman opsiyonel
        return None


def _protect_token(token: str) -> str:
    enc = _dpapi_crypt(str(token or "").encode("utf-8"), protect=True)
    if enc is None:
        return str(token or "")
    return _DPAPI_PREFIX + base64.b64encode(enc).decode("ascii")


def _unprotect_token(value: str) -> str:
    """dpapi: önekli değeri çözer; düz metin/başarısızlıkta olduğu gibi
    döner (eski kayıtlar ve Windows-dışı dosyalarla uyum)."""
    v = str(value or "")
    if not v.startswith(_DPAPI_PREFIX):
        return v
    try:
        raw = _dpapi_crypt(base64.b64decode(v[len(_DPAPI_PREFIX):]),
                           protect=False)
        return raw.decode("utf-8") if raw else ""
    except Exception:  # noqa: BLE001 — çözülemezse token'ı boşalt
        return ""


def _load() -> list[dict[str, Any]]:
    global _store
    if _store is None:
        try:
            raw = json.loads(DATA_PATH.read_text(encoding="utf-8"))
            _store = raw if isinstance(raw, list) else []
        except Exception:
            _store = []
        for b in _store:
            if isinstance(b, dict) and "token" in b:
                b["token"] = _unprotect_token(b["token"])
    return _store


def _save() -> None:
    try:
        DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
        # Disk kopyası: token'lar DPAPI ile şifrelenir, _store'daki
        # düz metin kayıtlara dokunulmaz.
        disk = []
        for b in (_store or []):
            bb = dict(b)
            if "token" in bb:
                bb["token"] = _protect_token(bb["token"])
            disk.append(bb)
        tmp = DATA_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(disk, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(DATA_PATH)
    except Exception:
        pass


def add(name: str, token: str, chat_id: str | int) -> dict[str, Any]:
    """Yeni bot kaydı — token: `123456:ABC...` (Telegram BotFather)."""
    token = (token or "").strip()
    if not token or ":" not in token:
        return {"ok": False, "error": "Geçersiz token biçimi "
                "(örn. 123456:ABC-DEF...)"}
    if any(b["token"] == token for b in _load()):
        return {"ok": False, "error": "Bu token zaten kayıtlı"}
    rec = {"id": uuid.uuid4().hex[:10], "name": name.strip() or "bot",
           "token": token, "chat_id": str(chat_id).strip(),
           "chat_ids": [str(chat_id).strip()],
           "enabled": True, "created": time.time(),
           "poll_offset": 0, "conversations": {}}
    _load().append(rec)
    _save()
    return {"ok": True, "bot": public(rec)}


def chats(bot: dict[str, Any]) -> list[str]:
    """Botun izinli chat_id listesi — chat_ids yoksa eski tek
    chat_id alanına düşer (geriye dönük uyum)."""
    ids = bot.get("chat_ids")
    if isinstance(ids, list) and ids:
        return [str(c) for c in ids]
    cid = str(bot.get("chat_id") or "").strip()
    return [cid] if cid else []


def chat_allowed(bot: dict[str, Any], chat_id: str | int) -> bool:
    return str(chat_id) in chats(bot)


def add_chat(bot_id: str, chat_id: str | int) -> bool:
    """İkinci cihaz/grup chat_id'sini whitelist'e ekler."""
    cid = str(chat_id).strip()
    if not cid:
        return False
    for b in _load():
        if b["id"] == bot_id:
            ids = chats(b)
            if cid not in ids:
                ids.append(cid)
            b["chat_ids"] = ids
            b["chat_id"] = ids[0]          # birincil = ilk kayıtlı
            _save()
            return True
    return False


def remove_chat(bot_id: str, chat_id: str | int) -> bool:
    """chat_id'yi whitelist'ten çıkarır; liste boşalırsa False."""
    cid = str(chat_id)
    for b in _load():
        if b["id"] == bot_id:
            ids = [c for c in chats(b) if c != cid]
            if len(ids) == len(chats(b)) or not ids:
                return False
            b["chat_ids"] = ids
            b["chat_id"] = ids[0]
            convs = b.get("conversations") or {}
            convs.pop(cid, None)
            b["conversations"] = convs
            _save()
            return True
    return False


def remove(bot_id: str) -> bool:
    global _store
    bots = _load()
    n = len(bots)
    _store = [b for b in bots if b["id"] != bot_id]
    if len(_store) != n:
        _save()
        return True
    return False


def set_enabled(bot_id: str, enabled: bool) -> bool:
    for b in _load():
        if b["id"] == bot_id:
            b["enabled"] = bool(enabled)
            _save()
            return True
    return False


def set_conversation(bot_id: str, conv_id: str | None,
                     chat_id: str | int | None = None) -> None:
    """Sohbet başına konuşma bağlamı — chat_id verilirse o sohbetin
    konuşması güncellenir; yoksa birincil (eski davranış)."""
    for b in _load():
        if b["id"] == bot_id:
            convs = b.get("conversations")
            if not isinstance(convs, dict):
                convs = {}
                old = b.get("conversation_id")
                if old:
                    convs[str(b.get("chat_id") or "")] = old
            key = str(chat_id if chat_id is not None
                      else b.get("chat_id") or "")
            if conv_id:
                convs[key] = conv_id
            else:
                convs.pop(key, None)
            b["conversations"] = convs
            # geriye dönük: birincil sohbetin konuşması eski alanda da
            if key == str(b.get("chat_id") or ""):
                b["conversation_id"] = conv_id
            _save()
            return


def conversation_for(bot: dict[str, Any],
                     chat_id: str | int) -> str | None:
    """Belirli bir chat_id'nin aktif konuşması."""
    convs = bot.get("conversations")
    if isinstance(convs, dict):
        cid = str(chat_id)
        if cid in convs:
            return convs[cid]
        if str(chat_id) == str(bot.get("chat_id") or "") \
                and bot.get("conversation_id"):
            return bot["conversation_id"]
    return None


def set_poll_offset(bot_id: str, offset: int) -> None:
    """Polling işçisinin getUpdates offset'i — bot başına saklanır,
    yeniden başlatmada işlenmiş mesajlar tekrar okunmaz."""
    for b in _load():
        if b["id"] == bot_id:
            b["poll_offset"] = int(offset)
            _save()
            return


def public(b: dict[str, Any]) -> dict[str, Any]:
    """Token'ı listelemede maskele — sadece son 6 karakter."""
    t = b.get("token", "")
    return {**b, "token": ("…" + t[-6:]) if len(t) > 6 else "…"}


def list_bots() -> list[dict[str, Any]]:
    return [public(b) for b in _load()]


def by_token(token: str) -> dict[str, Any] | None:
    for b in _load():
        if b.get("token") == token:
            return b
    return None


def parse_update(body: dict[str, Any]) -> dict[str, Any] | None:
    """Telegram Update JSON → {chat_id, text} | {chat_id, voice}
    | {chat_id, callback} | None.

    Metin mesajları `text`, sesli notlar `voice` (file_id), inline
    buton dokunuşları `callback` (id+data+message_id) taşır; diğer
    türler (fotoğraf, sticker vb.) elenir.
    """
    cb = (body or {}).get("callback_query") or {}
    if cb:
        msg = cb.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        if chat_id is None:
            return None
        return {"chat_id": str(chat_id),
                "callback": {"id": cb.get("id"),
                             "data": str(cb.get("data") or "")[:64],
                             "message_id": msg.get("message_id")}}
    msg = (body or {}).get("message") or {}
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return None
    text = (msg.get("text") or "").strip()
    if text:
        return {"chat_id": str(chat_id), "text": text[:4000]}
    voice = msg.get("voice") or msg.get("audio") or {}
    fid = voice.get("file_id")
    if fid:
        return {"chat_id": str(chat_id), "voice": fid,
                "mime": voice.get("mime_type") or ""}
    return None
