"""Dosya gezgini endpoint'leri — politika kapılı okuma/yazma."""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from jarviscore.server import app as _srv

router = APIRouter()


class FsWriteIn(BaseModel):
    path: str
    content: str
    approved: bool = False


class OpenPathIn(BaseModel):
    path: str


@router.get("/api/fs/list")
def fs_list(path: str = "."):
    return _srv.tools.list_dir(path).to_dict()


@router.get("/api/fs/read")
def fs_read(path: str):
    return _srv.tools.read_file(path).to_dict()


@router.post("/api/fs/open")
def fs_open(body: OpenPathIn):
    """Klasörü/dosyayı Windows Gezgini'nde açar (çıktı klasörü vb.)."""
    p = Path(body.path).expanduser()
    if not p.exists():
        raise HTTPException(404, "Yol bulunamadı")
    subprocess.Popen(["explorer", str(p)])
    _srv.journal.append("system", f"Geçiş açıldı: {p}")
    return {"ok": True}


@router.get("/api/fs/file")
def fs_file(path: str, approved: bool = False):
    """Dosya gezginindeki ikili dosyaları (görsel/PDF) önizleme için servis eder.

    Doğrudan FileResponse dönmek ToolLayer'ı bypass ederdi; önce okuma
    politika kapısından (finans engeli + mod + konum + journal) geçilir.
    """
    early = _srv.tools.check_read(path, approved=approved)
    if early is not None:
        detail = early.data or {}
        if detail.get("pending_approval"):
            raise HTTPException(409, detail.get("reason") or "Onay gerekli")
        raise HTTPException(403, detail.get("error") or "Okuma reddedildi")
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise HTTPException(404, "Dosya bulunamadı")
    return FileResponse(p)


@router.post("/api/fs/write")
def fs_write(body: FsWriteIn):
    return _srv.tools.write_file(body.path, body.content,
                                 approved=body.approved).to_dict()
