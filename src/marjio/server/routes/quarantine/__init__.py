"""Karantina endpoint'leri — üçüncü taraf kod onay akışı."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel

from marjio.core.quarantine import quarantine

router = APIRouter()


class QuarantineIn(BaseModel):
    path: str
    name: str | None = None
    origin: str = ""


@router.get("/api/quarantine")
def quarantine_list():
    return {"items": quarantine.list()}


@router.post("/api/quarantine")
def quarantine_submit(body: QuarantineIn):
    res = quarantine.submit(body.path, name=body.name, origin=body.origin)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error"))
    return res


@router.get("/api/quarantine/{qid}/content")
def quarantine_content(qid: str):
    """Onay öncesi güvenli dosya önizlemesi (metin: ilk 8 KB)."""
    res = quarantine.content(qid)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error"))
    return res


@router.delete("/api/quarantine/{qid}")
def quarantine_delete(qid: str):
    res = quarantine.delete(qid)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error"))
    return res


@router.post("/api/quarantine/purge")
def quarantine_purge(body: dict | None = None):
    """Kararı verilmiş kayıtları toplu temizler (pending=False ile
    bekleyenler korunur)."""
    pending = bool((body or {}).get("pending"))
    return quarantine.purge(pending=pending)


@router.post("/api/quarantine/{qid}/decision")
def quarantine_decide(qid: str, body: dict):
    approve = bool(body.get("approve"))
    res = quarantine.decide(qid, approve)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error"))
    return res


_UPLOAD_MAX = 50 * 1024 * 1024   # karantina upload tavanı (50MB)


@router.post("/api/quarantine/upload")
async def quarantine_upload(file: UploadFile):
    """Sürükle-bırak ile gelen dosyayı karantinaya alır (tarama + pending)."""
    suffix = Path(file.filename or "blob").suffix
    fd, tmp = tempfile.mkstemp(suffix=suffix)
    try:
        # parçalı oku — dev dosya belleği şişirmesin
        total = 0
        with os.fdopen(fd, "wb") as f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > _UPLOAD_MAX:
                    raise HTTPException(
                        400, f"Dosya {_UPLOAD_MAX // (1024*1024)}MB "
                             "sınırını aşıyor")
                f.write(chunk)
        res = quarantine.submit(tmp, name=file.filename or "upload",
                                origin="ui-sürükle-bırak")
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if not res.get("ok"):
        raise HTTPException(400, res.get("error"))
    return res
