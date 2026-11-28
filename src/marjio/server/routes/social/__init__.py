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

from marjio.core.social.base import PostContent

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
    from marjio.core.social.credentials import PLATFORMS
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


# --- taslak stüdyosu ---------------------------------------------------------

def _draft_store():
    return getattr(_srv, "draft_store", None)


@router.get("/api/social/drafts")
def social_drafts(status: str | None = None):
    store = _draft_store()
    if store is None:
        return {"drafts": []}
    return {"drafts": store.list(status=status or None)}


@router.get("/api/social/drafts/{did}")
def social_draft(did: str):
    store = _draft_store()
    rec = store.get(did) if store else None
    if not rec:
        raise HTTPException(404, "Taslak bulunamadı")
    return rec


class DraftEditIn(BaseModel):
    edits: dict[str, dict[str, Any]] = {}


@router.post("/api/social/drafts/{did}/edit")
def social_draft_edit(did: str, body: DraftEditIn):
    store = _draft_store()
    if store is None:
        raise HTTPException(503, "Taslak deposu yok")
    rec = store.get(did)
    if not rec:
        raise HTTPException(404, "Taslak bulunamadı")
    if rec.get("status") != "taslak":
        raise HTTPException(400, f"Taslak '{rec.get('status')}' — "
                            "yalnızca taslaklar düzenlenebilir")
    done = []
    for platform, fields in (body.edits or {}).items():
        if store.edit_draft(did, platform, fields or {}):
            done.append(platform)
    _srv.journal.append("social",
                        f"Taslak düzenlendi: {did} → {', '.join(done)}",
                        data={"draft_id": did, "platforms": done})
    return {"ok": True, "edited": done}


@router.post("/api/social/drafts/{did}/discard")
def social_draft_discard(did: str):
    store = _draft_store()
    if store is None:
        raise HTTPException(503, "Taslak deposu yok")
    rec = store.get(did)
    if not rec:
        raise HTTPException(404, "Taslak bulunamadı")
    if rec.get("status") != "taslak":
        raise HTTPException(400, "Yalnızca taslaklar vazgeçilebilir")
    store.set_status(did, "vazgeçildi")
    _srv.journal.append("social", f"Taslak vazgeçildi: {did}",
                        data={"draft_id": did, "topic": rec.get("topic")})
    return {"ok": True}


@router.post("/api/social/drafts/{did}/publish")
def social_draft_publish(did: str):
    """Taslağı tüm platformlara paylaşır — SOCIAL_POST politikası."""
    store = _draft_store()
    pipe = getattr(_srv, "content_pipeline", None)
    if store is None or pipe is None:
        raise HTTPException(503, "İçerik hattı kullanılamıyor")
    rec = store.get(did)
    if not rec:
        raise HTTPException(404, "Taslak bulunamadı")
    if rec.get("status") != "taslak":
        raise HTTPException(400, f"Taslak '{rec.get('status')}' — "
                            "yeniden paylaşılamaz")
    action = _srv.Action(
        type=_srv.ActionType.SOCIAL_POST,
        detail=f"taslak: {str(rec.get('topic') or '')[:100]}")
    decision = _srv.engine.evaluate(action)
    _srv._journal_decision(action, decision)
    if not decision.allowed:
        if decision.requires_approval:
            with _srv._PENDING_LOCK:
                _srv._pending_tools.append({
                    "kind": "content_post",
                    "topic": rec.get("topic"),
                    "drafts": rec.get("drafts") or {},
                    "draft_id": did,
                    "image": rec.get("image"),
                    "reason": decision.reason,
                    "risk": getattr(decision.risk, "value",
                                    decision.risk),
                    "rule": decision.matched_rule,
                    "_ts": time.time(),
                })
                _srv._pending_save()
            return {"ok": False, "requires_approval": True,
                    "reason": decision.reason,
                    "pending": len(_srv._pending_tools)}
        raise HTTPException(403, decision.reason)
    results = pipe.publish(rec.get("drafts") or {}, approved=True,
                           draft_id=did)
    return {"ok": all(r.ok for r in results.values()),
            "results": {p: r.to_dict() for p, r in results.items()}}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
