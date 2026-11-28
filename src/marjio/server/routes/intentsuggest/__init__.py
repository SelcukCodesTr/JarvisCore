"""P7 — tekrarlanan niyet → komut önerisi endpoint'leri.

Parent ``app.py`` içinde ``app.include_router(router)`` ile kaydeder; bu
modül yalnızca ``router`` dışa vurur. Depo yolu ``_srv.DATA`` üzerinden
geç bağlanır, böylece testler veri dizinini izole edebilir.
"""
from __future__ import annotations

import re
import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core.intentsuggest import normalize, store as _store

router = APIRouter()

MAX_INPUT = 500


class IntentIn(BaseModel):
    intent: str


class ConfirmIn(BaseModel):
    intent: str
    text: str


def _clean(value: Any, limit: int = MAX_INPUT) -> str:
    """Girdiyi metne çevirir, kırpar ve boşlukları sadeleştirir."""
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _tool_name(intent: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", normalize(intent)).strip("-")[:40]
    return "p7-" + (slug or "komut")


def _register_custom_command(intent: str) -> tuple[bool, str | None]:
    """Onay anında özel komutu kaydeder; hata yutulur (guard)."""
    try:
        from marjio.core import customtools
        res = customtools.add(
            _tool_name(intent), intent,
            description=f"P7 — tekrarlanan istekten otomatik kaydedildi: {intent}")
        if res.get("ok"):
            return True, str(res["tool"]["id"])
    except Exception:
        pass
    return False, None


def _journal(kind: str, summary: str, data: dict[str, Any]) -> None:
    try:
        _srv.journal.append(kind, summary, data=data)
    except Exception:
        pass


@router.get("/api/intent-suggestions")
def intent_suggestions_list():
    """Tüm niyet kayıtları ve bekleyen öneriler."""
    return {"items": _store.all(), "pending": _store.pending()}


@router.post("/api/intent-suggestions/observe")
def intent_suggestions_observe(body: IntentIn):
    """Bir niyetin görülme sayısını artırır (chat'ten çağrılır)."""
    intent = _clean(body.intent)
    if not intent:
        raise HTTPException(400, "intent gerekli")
    rec = _store.observe(intent)
    if rec is None:
        return {"ok": False, "ignored": True}
    return rec


@router.post("/api/intent-suggestions/suggest")
def intent_suggestions_suggest(body: IntentIn):
    """Öneriyi sunar; tekrar önerim penceresindeyse ``suggest=False``."""
    intent = _clean(body.intent)
    if not intent:
        raise HTTPException(400, "intent gerekli")
    text = _store.suggest(intent)
    return {"suggest": bool(text), "text": text}


@router.post("/api/intent-suggestions/confirm")
def intent_suggestions_confirm(body: ConfirmIn):
    """Kullanıcı yanıtını sınıflandırır; kabulde otonom kayıt yapar."""
    intent = _clean(body.intent)
    text = _clean(body.text)
    if not intent or not text:
        raise HTTPException(400, "intent ve text gerekli")

    result = _store.is_valid_confirmation(intent, text)
    if result is None:
        return {"result": "none", "registered": False,
                "message": "Onay ya da red ifadesi algılanamadı."}
    if result == "need_context":
        return {"result": "need_context", "registered": False,
                "message": ("Önce bir öneri sunmam gerekiyor; "
                            "ardından 'evet' ile onaylayabilirsin.")}
    if result == "reject":
        _store.confirm(intent, accepted=False)
        return {"result": "reject", "registered": False,
                "message": "Tamam, bu öneriyi 30 gün süreyle sormayacağım."}

    _store.confirm(intent, accepted=True)
    registered, tool_id = _register_custom_command(intent)
    if tool_id:
        _store.attach_tool(intent, tool_id)
    _journal("system", "Komut kaydedildi", {
        "intent": intent,
        "normalized": normalize(intent),
        "tool_id": tool_id,
        "source": "intent-suggestions",
    })
    message = ("Tamam, bu isteği özel komut olarak kaydettim."
               if registered else
               "Öneriyi onayladım ama komut kaydedilemedi.")
    return {"result": "accept", "registered": registered, "message": message}


@router.delete("/api/intent-suggestions/{intent}")
def intent_suggestions_delete(intent: str):
    """Geri al: niyet kaydını ve kayıtlı özel komutu siler."""
    key = _clean(intent)
    if not key:
        raise HTTPException(400, "intent gerekli")
    rec = _store.get(key) or {}
    tool_id = rec.get("tool_id")
    removed = _store.resolve(key)
    tool_removed = False
    if tool_id:
        try:
            from marjio.core import customtools
            tool_removed = bool(customtools.remove(str(tool_id)))
        except Exception:
            pass
    _journal("system", "Komut önerisi geri alındı",
             {"intent": key, "tool_id": tool_id, "ts": time.time()})
    return {"ok": bool(removed or tool_removed),
            "record_removed": bool(removed),
            "tool_removed": bool(tool_removed)}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
