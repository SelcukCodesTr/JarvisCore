"""Sosyal medya endpoint'leri — hesap yönetimi + paylaşım.

Tüm paylaşım istekleri SOCIAL_POST eyleminden geçer: mod + onay
politikası engine.evaluate ile uygulanır; onay gerekiyorsa 409
+ pending onay nesnesi döner (UI'da onay akışı mevcut).
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from jarviscore.core.social.base import PostContent
from jarviscore.server import app as _srv

router = APIRouter()


class AccountIn(BaseModel):
    fields: dict[str, Any] = {}


class PostIn(BaseModel):
    platform: str
    text: str = ""
    title: str = ""
    media_paths: list[str] = []
    media_urls: list[str] = []
    kind: str = "post"
    tags: list[str] = []
    approved: bool = False


# --- hesaplar ----------------------------------------------------------------

@router.get("/api/social/status")
def social_status():
    return _srv.social.status()


@router.get("/api/social/accounts")
def social_accounts():
    return _srv.social.store.public_view()


@router.post("/api/social/accounts/{platform}")
def social_save_account(platform: str, body: AccountIn):
    from jarviscore.core.social.credentials import PLATFORMS
    if platform not in PLATFORMS:
        raise HTTPException(400, f"Bilinmeyen platform: {platform}")
    fields = {k: v for k, v in (body.fields or {}).items()
              if v not in (None, "")}
    if not fields:
        raise HTTPException(400, "Boş alan seti")
    saved = _srv.social.store.save(platform, **fields)
    _srv.journal.append("system",
                        f"Sosyal hesap güncellendi: {platform}",
                        data={"platform": platform,
                              "fields": sorted(saved.keys())})
    return {"ok": True, "platform": platform,
            "configured": _srv.social.store.configured(platform)}


@router.post("/api/social/accounts/{platform}/verify")
def social_verify(platform: str):
    """Kayıtlı kimlik bilgisinin gerçekten çalıştığını sınar."""
    ok, detail = _srv.social.verify(platform)
    _srv.journal.append("system",
                        f"Sosyal hesap doğrulandı: {platform} → "
                        f"{'OK' if ok else 'HATA'} {detail[:100]}",
                        data={"platform": platform, "ok": ok})
    return {"ok": ok, "detail": detail}


@router.delete("/api/social/accounts/{platform}")
def social_remove_account(platform: str):
    ok = _srv.social.store.remove(platform)
    if ok:
        _srv.journal.append("system",
                            f"Sosyal hesap kaldırıldı: {platform}",
                            data={"platform": platform})
    return {"ok": ok}


# --- paylaşım ------------------------------------------------------------------

@router.post("/api/social/post")
def social_post(body: PostIn):
    """İçeriği platforma gönder — SOCIAL_POST politikası uygulanır."""
    if body.platform not in ("instagram", "youtube", "tiktok"):
        raise HTTPException(400, f"Bilinmeyen platform: {body.platform}")
    action = _srv.Action(
        type=_srv.ActionType.SOCIAL_POST,
        detail=f"{body.platform}: {(body.title or body.text)[:120]}")
    decision = _srv.engine.evaluate(action)
    _srv._journal_decision(action, decision)
    if not decision.allowed:
        if decision.requires_approval:
            # Onay akışına düşür — mevcut pending mekanizması
            kind = "social_post"
            with _srv._PENDING_LOCK:
                _srv._pending_tools.append({
                    "kind": kind,
                    "platform": body.platform,
                    "content": body.model_dump(),
                    "reason": decision.reason,
                    "risk": decision.risk.value,
                    "rule": decision.matched_rule,
                    "_ts": time.time(),
                })
                _srv._pending_save()
            return {"ok": False, "requires_approval": True,
                    "reason": decision.reason,
                    "pending": len(_srv._pending_tools)}
        raise HTTPException(403, decision.reason)
    content = PostContent(
        text=body.text, title=body.title,
        media_paths=body.media_paths, media_urls=body.media_urls,
        kind=body.kind, tags=body.tags)
    res = _srv.social.post(body.platform, content,
                           approved=body.approved or decision.allowed)
    return {"ok": res.ok, "result": res.to_dict()}
