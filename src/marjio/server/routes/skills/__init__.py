"""Skill adayları + skillpack endpoint'leri."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core import skillpacks
from marjio.core import skills as _skills

router = APIRouter()


# ---------- skill adayları (skill-from-success) ----------

@router.get("/api/skills")
def skills_list(status: str | None = None):
    return {"skills": _skills.list_skills(status)}


class SkillStatusIn(BaseModel):
    status: str  # approved | rejected | watching


@router.post("/api/skills/{sid}/status")
def skills_set_status(sid: str, body: SkillStatusIn):
    rec = _skills.set_status(sid, body.status)
    if rec is None:
        raise HTTPException(404, "Skill bulunamadı veya geçersiz durum")
    _srv.journal.append("skills", f"Skill {body.status}: {sid}",
                        data={"skill_id": sid})
    return {"ok": True, "skill": rec}


@router.delete("/api/skills/{sid}")
def skills_remove(sid: str):
    if not _skills.remove(sid):
        raise HTTPException(404, "Skill bulunamadı")
    _srv.journal.append("skills", f"Skill silindi: {sid}")
    return {"ok": True}


@router.post("/api/skills/{sid}/invoke")
def skills_invoke(sid: str):
    """Onaylı skill'in tekrar çalıştırma paketini döner."""
    inv = _skills.invoke(sid)
    if inv is None:
        raise HTTPException(404, "Skill yok veya onaylı değil")
    _srv.journal.append("skills", f"Skill çağrıldı: {sid}",
                        data={"skill_id": sid})
    return {"ok": True, **inv}


@router.post("/api/skills/{sid}/export")
def skills_export(sid: str):
    """Onaylı skill adayını SKILL.md bilgi paketine dönüştürür."""
    rec = _skills.get(sid)
    if rec is None or rec.get("status") != "approved":
        raise HTTPException(404, "Skill yok veya onaylı değil")
    try:
        res = skillpacks.pack_from_skill(rec)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _srv.journal.append("skills", f"Skill paketlendi: {res['name']}",
                        data={"skill_id": sid, "pack": res["name"]})
    return res


# ---------- skillpacks (SKILL.md bilgi paketleri — Faz 20) ----------

@router.get("/api/skillpacks")
def skillpacks_list():
    packs = skillpacks.list_packs()
    out = []
    for p in packs:
        man = p.get("manifest") or {}
        out.append({"name": p["name"], "description": p["description"],
                    "enabled": p.get("enabled", True),
                    "triggers": p["triggers"],
                    "kind": man.get("kind") or "skill",
                    "capabilities": man.get("capabilities") or [],
                    "tools": man.get("tools") or [],
                    "version": man.get("version") or "",
                    "has_manifest": bool(p.get("manifest"))})
    return {"packs": out, "dir": str(skillpacks.PACKS_DIR)}


class SkillPackInstallIn(BaseModel):
    path: str = ""
    name: str | None = None
    github_ref: str | None = None  # "github:owner/repo@branch!yol/SKILL.md"


@router.post("/api/skillpacks/install")
def skillpacks_install(body: SkillPackInstallIn):
    """Yerel SKILL.md/dizinini veya GitHub referansını paket kurar."""
    try:
        if body.github_ref:
            res = skillpacks.install_from_github(body.github_ref)
        else:
            if not body.path:
                raise ValueError("path veya github_ref gerekli")
            res = skillpacks.install(Path(body.path), name=body.name)
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e))
    _srv.journal.append("skills", f"Skill paketi kuruldu: {res['name']}",
                        data={"pack": res["name"]})
    return res


@router.get("/api/skillpacks/search")
def skillpacks_search(q: str, limit: int = 8):
    """GitHub'da SKILL.md içeren repoları arar (internet araması)."""
    from marjio.core import skillsearch
    return skillsearch.search(q, limit=min(limit, 12))


class SkillPackEnableIn(BaseModel):
    enabled: bool


@router.post("/api/skillpacks/{name}/enable")
def skillpacks_enable(name: str, body: SkillPackEnableIn):
    """Paketi açar/kapatır — kapalı paket bağlama enjekte edilmez."""
    if not skillpacks.set_enabled(name, body.enabled):
        raise HTTPException(404, "Paket bulunamadı")
    _srv.journal.append("skills",
                        f"Skill paketi {'açıldı' if body.enabled else 'kapatıldı'}: {name}")
    return {"ok": True, "name": name, "enabled": body.enabled}


@router.delete("/api/skillpacks/{name}")
def skillpacks_remove(name: str):
    if not skillpacks.remove(name):
        raise HTTPException(404, "Paket bulunamadı")
    _srv.journal.append("skills", f"Skill paketi kaldırıldı: {name}")
    return {"ok": True}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
