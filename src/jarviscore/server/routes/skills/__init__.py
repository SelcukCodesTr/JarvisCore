"""Skill adayları + skillpack endpoint'leri."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from jarviscore.core import skillpacks
from jarviscore.core import skills as _skills
from jarviscore.server import app as _srv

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
    _srv.journal.append("system", f"Skill {body.status}: {sid}",
                        data={"skill_id": sid})
    return {"ok": True, "skill": rec}


@router.post("/api/skills/{sid}/invoke")
def skills_invoke(sid: str):
    """Onaylı skill'in tekrar çalıştırma paketini döner."""
    inv = _skills.invoke(sid)
    if inv is None:
        raise HTTPException(404, "Skill yok veya onaylı değil")
    _srv.journal.append("tool", f"Skill çağrıldı: {sid}",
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
    _srv.journal.append("system", f"Skill paketlendi: {res['name']}",
                        data={"skill_id": sid, "pack": res["name"]})
    return res


# ---------- skillpacks (SKILL.md bilgi paketleri — Faz 20) ----------

@router.get("/api/skillpacks")
def skillpacks_list():
    packs = skillpacks.list_packs()
    return {"packs": [{"name": p["name"], "description": p["description"],
                       "triggers": p["triggers"]} for p in packs],
            "dir": str(skillpacks.PACKS_DIR)}


class SkillPackInstallIn(BaseModel):
    path: str
    name: str | None = None


@router.post("/api/skillpacks/install")
def skillpacks_install(body: SkillPackInstallIn):
    """Yerel SKILL.md/dizinini paket olarak kurar (yalnızca .md)."""
    try:
        res = skillpacks.install(Path(body.path), name=body.name)
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e))
    _srv.journal.append("system", f"Skill paketi kuruldu: {res['name']}",
                        data={"pack": res["name"]})
    return res


@router.delete("/api/skillpacks/{name}")
def skillpacks_remove(name: str):
    if not skillpacks.remove(name):
        raise HTTPException(404, "Paket bulunamadı")
    _srv.journal.append("system", f"Skill paketi kaldırıldı: {name}")
    return {"ok": True}
