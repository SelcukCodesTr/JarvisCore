"""Görev kuyruğu endpoint'leri — /api/tasks + proje görevleri."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from marjio.server.schemas import TaskIn, TaskStatusIn  # noqa: F401 — C16: app import'u tetiklemez

router = APIRouter()


@router.get("/api/tasks")
def tasks_list(status: str | None = None):
    return {"items": _srv.task_queue.list(status=status)}


@router.post("/api/tasks")
def tasks_enqueue(body: dict):
    kind = body.get("kind")
    if not kind:
        raise HTTPException(400, "kind gerekli")
    # Genel türler şu an tüketicisiz — 'queued' kalır ve asla çalışmaz.
    # Yalnızca video (kendi worker'ı var) ve kayıt amaçlı türlere izin.
    if kind not in ("video", "note"):
        raise HTTPException(
            400, f"Desteklenmeyen görev türü: {kind}. "
                 "Şu an yalnızca 'video' arka planda çalışır; "
                 "diğer türler kuyruğa alınıp asla tüketilmezdi.")
    task = _srv.task_queue.enqueue(kind, body.get("payload") or {},
                                   priority=int(body.get("priority", 5)),
                                   depends_on=body.get("depends_on"))
    _srv.journal.append("system", f"Görev kuyruğa alındı: {kind}",
                        data={"task_id": task["id"]})
    return task


@router.post("/api/tasks/{tid}/cancel")
def tasks_cancel(tid: str):
    t = _srv.task_queue.cancel(tid)
    if not t:
        raise HTTPException(404, "Görev yok")
    return t


# ---------- proje görevleri ----------

@router.get("/api/projects/{pid}/tasks")
def project_tasks(pid: str):
    if not _srv.workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    return {"tasks": _srv.workspaces.list_tasks(pid)}


@router.post("/api/projects/{pid}/tasks")
def add_project_task(pid: str, body: TaskIn):
    if not _srv.workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    task = _srv.workspaces.add_task(pid, body.title,
                                    description=body.description,
                                    priority=body.priority)
    _srv.journal.append("system", f"Görev eklendi: {body.title}",
                        data={"project_id": pid, "task_id": task["id"]})
    return task


@router.post("/api/projects/{pid}/tasks/{tid}/status")
def set_task_status(pid: str, tid: str, body: TaskStatusIn):
    if not _srv.workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    if not _srv.workspaces.set_task_status(pid, tid, body.status):
        raise HTTPException(400, "Geçersiz görev veya durum")
    _srv.journal.append("system", f"Görev durumu: {body.status}",
                        data={"project_id": pid, "task_id": tid})
    return {"ok": True}


@router.delete("/api/projects/{pid}/tasks/{tid}")
def delete_task(pid: str, tid: str):
    if not _srv.workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    if not _srv.workspaces.remove_task(pid, tid):
        raise HTTPException(404, "Görev bulunamadı")
    return {"ok": True}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
