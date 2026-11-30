"""Artifact (eser) endpoint'leri — kalıcı üretim deposu."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core import artifacts

router = APIRouter()


class ArtifactIn(BaseModel):
    title: str = "eser"
    kind: str = "markdown"
    content: str = ""
    conversation_id: str = ""
    project_id: str = ""


class ArtifactUpdateIn(BaseModel):
    content: str | None = None
    title: str | None = None
    note: str = ""


@router.get("/api/artifacts")
def artifacts_list(conversation_id: str = "", limit: int = 200):
    return {"artifacts": artifacts.listing(
        conversation_id=conversation_id, limit=min(limit, 500))}


@router.post("/api/artifacts")
def artifacts_create(body: ArtifactIn):
    res = artifacts.create(
        body.title, body.kind, body.content,
        conversation_id=body.conversation_id,
        project_id=body.project_id)
    if res.get("ok"):
        _srv.journal.append(
            "artifacts", f"Eser oluşturuldu: {body.title}",
            data={"id": res["id"], "kind": body.kind})
    return res


@router.get("/api/artifacts/{aid}")
def artifacts_get(aid: str):
    a = artifacts.get(aid)
    if a is None:
        raise HTTPException(404, "eser bulunamadı")
    return {"artifact": a}


@router.put("/api/artifacts/{aid}")
def artifacts_update(aid: str, body: ArtifactUpdateIn):
    res = artifacts.update(aid, content=body.content,
                           title=body.title, note=body.note)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error") or "güncellenemedi")
    _srv.journal.append("artifacts", f"Eser güncellendi: {aid}",
                        data={"id": aid})
    return res


@router.delete("/api/artifacts/{aid}")
def artifacts_delete(aid: str):
    if not artifacts.delete(aid):
        raise HTTPException(404, "eser bulunamadı")
    _srv.journal.append("artifacts", f"Eser silindi: {aid}")
    return {"ok": True}


@router.get("/api/artifacts/{aid}/versions")
def artifacts_versions(aid: str):
    vs = artifacts.versions(aid)
    if vs is None:
        raise HTTPException(404, "eser bulunamadı")
    a = artifacts.get(aid) or {}
    return {"versions": vs, "current": a.get("current")}


@router.get("/api/artifacts/{aid}/versions/{v}")
def artifacts_version(aid: str, v: int):
    content = artifacts.version_content(aid, v)
    if content is None:
        raise HTTPException(404, "sürüm bulunamadı")
    return {"version": v, "content": content}


@router.get("/eser/{aid}", include_in_schema=False)
def artifact_share_page(aid: str):
    """Paylaşılabilir bağımsız eser sayfası — `/eser/<id>` linki
    bookmark'lanabilir/kopyalanabilir; salt-okunur görünüm."""
    import html as _html  # noqa: PLC0415
    from fastapi.responses import HTMLResponse  # noqa: PLC0415
    from marjio.core import artifact_export  # noqa: PLC0415
    a = artifacts.get(aid)
    if a is None:
        raise HTTPException(404, "eser bulunamadı")
    kind = str(a.get("kind") or "text")
    title = str(a.get("title") or "eser")
    try:
        if kind in ("code", "text"):
            body = ("<pre style='white-space:pre-wrap;"
                    "font-family:Consolas,monospace'>"
                    + _html.escape(str(a.get("content") or ""))
                    + "</pre>")
            return HTMLResponse(
                "<!doctype html><meta charset='utf-8'><title>"
                + _html.escape(title) + "</title>"
                "<body style='max-width:52rem;margin:2rem auto;"
                "font-family:system-ui;padding:0 1rem'>"
                "<h1>" + _html.escape(title) + "</h1>" + body
                + "</body>")
        data, _, _ = artifact_export.export(aid, "page")
        return HTMLResponse(data.decode("utf-8"))
    except Exception:
        # export bağımlılığı yoksa bile sayfa açılsın
        return HTMLResponse(
            "<!doctype html><meta charset='utf-8'><title>"
            + _html.escape(title) + "</title><body><h1>"
            + _html.escape(title) + "</h1><pre>"
            + _html.escape(str(a.get("content") or "")[:200000])
            + "</pre></body>")


@router.get("/api/artifacts/{aid}/export")
def artifacts_export(aid: str, format: str = "md"):
    """Eseri dosya olarak indirir — md/html/txt/docx/pdf/pptx."""
    from fastapi.responses import Response  # noqa: PLC0415
    from marjio.core import artifact_export  # noqa: PLC0415
    try:
        data, filename, mime = artifact_export.export(aid, format)
    except KeyError:
        raise HTTPException(404, "eser bulunamadı")
    except ValueError as e:
        raise HTTPException(400, str(e))
    _srv.journal.append("artifacts",
                        f"Eser dışa aktarıldı: {aid} → {format}",
                        data={"id": aid, "format": format})
    return Response(
        content=data, media_type=mime,
        headers={"Content-Disposition":
                 f'attachment; filename="{filename}"'})


from marjio.server import app as _srv  # noqa: E402 — C16: tembel import
