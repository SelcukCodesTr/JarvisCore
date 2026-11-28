"""Bilgi besleme hattı — `/api/knowledge/*` (RAG ingestion).

Dosya/klasör/URL/serbest metin → `core/ingest` → vectormem `kind="doc"`.
Dosya okuma `tools.check_read` politika kapısından geçer (finans
engeli + mod + konum + journal); URL çekimi `websearch.fetch_url`'in
kendi http/https kısıtıyla sınırlıdır.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()


class IngestIn(BaseModel):
    path: str = ""
    url: str = ""
    text: str = ""
    title: str = ""
    project_id: str = ""


def _check_path(path: str) -> None:
    """Dosya/klasör okuma politika kapısı — reddedilirse HTTP hatası."""
    early = _srv.tools.check_read(path)
    if early is not None:
        detail = early.data or {}
        if detail.get("pending_approval"):
            raise HTTPException(409, detail.get("reason") or "Onay gerekli")
        raise HTTPException(403, detail.get("error") or "Okuma reddedildi")


@router.post("/api/knowledge/ingest")
def knowledge_ingest(body: IngestIn):
    """Tek kaynak ingest: path (dosya/klasör) | url | text — biri zorunlu."""
    from marjio.core import ingest as _ing  # noqa: PLC0415
    kinds = [bool(body.path), bool(body.url), bool(body.text)]
    if sum(kinds) != 1:
        raise HTTPException(400, "Tam olarak biri gerekli: path | url | text")
    try:
        if body.path:
            _check_path(body.path)
            from pathlib import Path as _P  # noqa: PLC0415
            p = _P(body.path).expanduser()
            res = (_ing.ingest_dir(p, project_id=body.project_id)
                   if p.is_dir() else
                   _ing.ingest_file(p, project_id=body.project_id))
        elif body.url:
            res = _ing.ingest_url(body.url, project_id=body.project_id)
        else:
            res = _ing.ingest_text(body.text, title=body.title,
                                   project_id=body.project_id)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": str(e)[:200]}
    try:
        _srv.journal.append(
            "knowledge",
            f"[ingest] {body.path or body.url or '(metin)'} → "
            f"{res.get('doc', {}).get('id') or res.get('ingested') or 'hata'}",
            data={"ok": res.get("ok"),
                  "doc_id": (res.get("doc") or {}).get("id"),
                  "project_id": body.project_id})
    except Exception:  # noqa: BLE001
        pass
    return res


@router.get("/api/knowledge/docs")
def knowledge_docs():
    """İndekslenmiş belge kayıtları (yeniden eskiye)."""
    from marjio.core import ingest as _ing  # noqa: PLC0415
    return {"docs": _ing.list_docs()}


@router.delete("/api/knowledge/docs/{doc_id}")
def knowledge_doc_delete(doc_id: str):
    """Belgeyi indeksten ve kayıt defterinden kaldırır."""
    from marjio.core import ingest as _ing  # noqa: PLC0415
    ok = _ing.remove(doc_id)
    if not ok:
        raise HTTPException(404, "Belge bulunamadı")
    return {"ok": True, "doc_id": doc_id}


class SearchIn(BaseModel):
    q: str = ""
    k: int = 5
    project_id: str = ""


@router.post("/api/knowledge/search")
def knowledge_search(body: SearchIn):
    """Yalnızca belge parçalarında anlamsal arama (test/önizleme)."""
    from marjio.core import vectormem as _vm  # noqa: PLC0415
    hits = _vm.search(body.q, k=max(1, min(body.k, 20)), kind="doc",
                      project_id=body.project_id or None)
    return {"query": body.q, "hits": hits}


@router.get("/api/knowledge/stats")
def knowledge_stats():
    """Kayıtlı belge sayısı + toplam parça."""
    from marjio.core import ingest as _ing  # noqa: PLC0415
    docs = _ing.list_docs()
    return {"docs": len(docs),
            "chunks": sum(int(d.get("chunks") or 0) for d in docs),
            "chars": sum(int(d.get("chars") or 0) for d in docs)}


from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
