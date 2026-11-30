"""Proje endpoint'leri — liste, sağlık skoru, CRUD, hafıza."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core.scaffold import scaffold_project, starter_tasks
from marjio.server.schemas import ProjectIn  # noqa: F401 — C16: app import'u tetiklemez

router = APIRouter()


def _day_key(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _last7_days() -> list[str]:
    out = []
    for i in range(6, -1, -1):
        t = time.localtime(time.time() - i * 86400)
        out.append(time.strftime("%Y-%m-%d", t))
    return out


def _projects_health() -> dict[str, dict]:
    """Proje sağlık skoru — journal aktivitesi + görev tamamlama +
    hata oranından 0-100 puan. Tek taramada tüm projeler için.
    `pulse` son 7 günün günlük olay sayısı (listede mini çubuklar)."""
    week_ago = time.time() - 7 * 86400
    days7 = _last7_days()
    stats: dict[str, dict] = {}
    for e in _srv.journal.tail(30000):
        pid = (e.get("data") or {}).get("project_id")
        if not pid:
            continue
        s = stats.setdefault(pid, {"events": 0, "recent": 0,
                                   "errors": 0, "files": 0,
                                   "days": {}})
        s["events"] += 1
        ts = float(e.get("ts") or 0)
        if ts > week_ago:
            s["recent"] += 1
            dk = _day_key(ts)
            if dk in days7:
                s["days"][dk] = s["days"].get(dk, 0) + 1
        summary = str(e.get("summary", "")).lower()
        if "hata" in summary or "başarısız" in summary \
                or "reddedildi" in summary:
            s["errors"] += 1
        if e.get("kind") == "file_change":
            s["files"] += 1

    out = {}
    for p in _srv.workspaces.list_projects():
        pid = p["id"]
        s = stats.get(pid, {"events": 0, "recent": 0, "errors": 0,
                            "files": 0, "days": {}})
        tasks = _srv.workspaces.list_tasks(pid)
        done = sum(1 for t in tasks
                   if t.get("status") in ("tamamlandi", "done",
                                          "completed", "tamam"))
        total = len(tasks)

        score = 50
        score += min(30, s["recent"] // 2)          # haftalık aktivite
        score += min(10, s["files"] // 10)          # dosya üretimi
        if total:
            score += round(10 * done / total)        # görev tamamlama
        score -= min(30, s["errors"] * 5)            # hata cezası
        score = max(0, min(100, score))
        level = ("iyi" if score >= 70 else
                 "orta" if score >= 40 else "dikkat")
        out[pid] = {"score": score, "level": level,
                    "activity_7d": s["recent"], "files": s["files"],
                    "errors": s["errors"],
                    "tasks_done": done, "tasks_total": total,
                    "pulse": [s["days"].get(d, 0) for d in days7]}
    return out


@router.get("/api/projects")
def list_projects():
    health = _projects_health()
    projs = _srv.workspaces.list_projects()
    for p in projs:
        p["health"] = health.get(p["id"])
    return {"projects": projs}


def _create_project(name: str, root_path: str, description: str = "") -> dict:
    """Kayıt + iskelet + başlangıç görevleri. Politika ihlali → HTTPException."""
    root = Path(root_path)
    from marjio.policy.locations import classify_location
    from marjio.policy.model import LocationClass
    cls, rule = classify_location(str(root))
    if cls == LocationClass.FINANCE:
        raise HTTPException(403, "Finansal konumda proje oluşturulamaz.")
    if cls in (LocationClass.SYSTEM, LocationClass.PLATFORM_CORE):
        raise HTTPException(403, f"Kritik sistem konumunda proje "
                            f"oluşturulamaz ({rule}).")
    project = _srv.workspaces.create_project(name, root_path,
                                             description=description)
    project["location_class"] = cls.value

    scaffold = scaffold_project(_srv.tools, root_path, name, description)
    for title, prio in starter_tasks():
        _srv.workspaces.add_task(project["id"], title, priority=prio)

    _srv.journal.append("system", f"Proje oluşturuldu: {name}",
                        data={"project_id": project["id"],
                              "root": root_path,
                              "location_class": cls.value,
                              "scaffold": scaffold})
    # pytest/geçici dizinlerde açılan projelerin "Proje kökü"
    # kararları vektör/bellek gürültüsü üretiyordu — gerçek olmayan
    # kökler için kayıt düşülmez (vectormem.is_noise_entry ile aynı
    # desen; test projeleri bunları zaten geçici sayar).
    import re as _re
    if not _re.search(r"pytest-of-|[\\/]Temp[\\/]pytest",
                      str(root_path), _re.IGNORECASE):
        _srv.memory.remember(project["id"], "decision",
                             f"Proje kökü: {root_path} (sınıf: {cls.value})",
                             source="system")
    return {**project, "scaffold": scaffold,
            "starter_tasks": len(starter_tasks())}


@router.post("/api/projects")
def create_project(body: ProjectIn):
    return _create_project(body.name, body.root_path, body.description)


class ProjectPatchIn(BaseModel):
    archived: bool | None = None
    color: str | None = None
    name: str | None = None
    description: str | None = None
    root_path: str | None = None
    trust: str | None = None


_TRUST_LEVELS = ("low", "medium", "high")


@router.patch("/api/projects/{pid}")
def project_patch(pid: str, body: ProjectPatchIn):
    """Proje alanlarını günceller: arşivleme, renk, ad, güven seviyesi."""
    if not _srv.workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if "trust" in fields and fields["trust"] not in _TRUST_LEVELS:
        raise HTTPException(400, "trust low|medium|high olmalı")
    if "color" in fields and fields["color"] is not None:
        import re as _re
        if not _re.fullmatch(r"#[0-9a-fA-F]{6}", str(fields["color"])):
            raise HTTPException(400, "color #rrggbb biçiminde olmalı")
    p = _srv.workspaces.update_project(pid, **fields)
    _srv.journal.append("system", f"Proje güncellendi: {p['name']}",
                        data={"project_id": pid, "fields": list(fields)})
    return {"ok": True, "project": p}


@router.delete("/api/projects/{pid}")
def project_delete(pid: str):
    """Proje kaydını siler — klasör ve dosyalar korunur."""
    p = _srv.workspaces.get(pid)
    if not p:
        raise HTTPException(404, "Proje bulunamadı")
    if not _srv.workspaces.delete_project(pid):
        raise HTTPException(500, "Silinemedi")
    _srv.journal.append("system",
                        f"Proje kaydı silindi: {p['name']} "
                        f"(klasör korundu: {p['root_path']})",
                        data={"project_id": pid})
    return {"ok": True}


@router.get("/api/projects/{pid}/memory")
def project_memory(pid: str):
    if not _srv.workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    return {"entries": _srv.memory.recall(pid)}


@router.post("/api/projects/{pid}/memory")
def project_memory_add(pid: str, body: dict):
    """Kokpit'ten manuel hafıza kaydı — kind varsayılan 'not'."""
    if not _srv.workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    content = str(body.get("content") or "").strip()[:500]
    if not content:
        raise HTTPException(400, "İçerik boş olamaz")
    kind = str(body.get("kind") or "not").strip()[:40] or "not"
    entry = _srv.memory.remember(pid, kind, content)
    _srv.journal.append("system", f"Proje hafızasına eklendi: {kind}",
                        data={"project_id": pid})
    return {"ok": True, "entry": entry}


@router.delete("/api/projects/{pid}/memory/{entry_id}")
def project_memory_delete(pid: str, entry_id: str):
    if not _srv.workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    if not _srv.memory.forget(entry_id):
        raise HTTPException(404, "Kayıt bulunamadı")
    _srv.journal.append("system", f"Hafıza kaydı silindi: {entry_id}",
                        data={"project_id": pid})
    return {"ok": True}


@router.get("/api/projects/{pid}/cockpit")
def project_cockpit(pid: str):
    """Proje kokpiti: özet, görevler, hafıza, dosyalar, ilgili günlük."""
    import json as _json
    p = _srv.workspaces.get(pid)
    if not p:
        raise HTTPException(404, "Proje bulunamadı")

    tasks = _srv.workspaces.list_tasks(pid)
    mem = _srv.memory.recall(pid, limit=20)
    recent = [e for e in _srv.journal.tail(300)
              if pid in _json.dumps(e, ensure_ascii=False)]

    # Proje kapsamlı journal taraması — aktivite akışı, 7g nabız,
    # sıcak dosyalar tek geçişte çıkar (project_id contextvar'ı
    # chat turlarında dosya/araç kayıtlarına da etiketler).
    week_ago = time.time() - 7 * 86400
    days7 = _last7_days()
    pj_entries = [e for e in _srv.journal.tail(6000)
                  if (e.get("data") or {}).get("project_id") == pid]
    activity = [{"ts": e.get("ts"), "kind": e.get("kind"),
                 "summary": e.get("summary", "")}
                for e in reversed(pj_entries[-12:])]
    pulse_map: dict[str, int] = {}
    hot: dict[str, int] = {}
    for e in pj_entries:
        ts = float(e.get("ts") or 0)
        if ts >= week_ago:
            dk = _day_key(ts)
            if dk in days7:
                pulse_map[dk] = pulse_map.get(dk, 0) + 1
        if e.get("kind") == "file_change":
            fp = str((e.get("data") or {}).get("path") or "")
            if fp:
                hot[fp] = hot.get(fp, 0) + 1
    pulse = [pulse_map.get(d, 0) for d in days7]
    root_l = str(p.get("root_path") or "").lower().rstrip("\\/")
    hot_files = []
    for fp, n in sorted(hot.items(), key=lambda x: -x[1])[:5]:
        rel = fp
        if root_l and fp.lower().startswith(root_l):
            rel = fp[len(root_l):].lstrip("\\/") or fp
        hot_files.append({"path": fp, "rel": rel, "count": n})

    listing = _srv.tools.list_dir(p["root_path"])
    all_entries = listing.data.get("entries", []) if listing.ok else []
    files = all_entries[:50]

    from marjio.policy.locations import classify_location
    loc_cls, loc_rule = classify_location(p["root_path"])

    # Sıradaki görev — açıklar arasında 'suruyor' önce, sonra öncelik
    # + en eski. UI'da "başlayalım mı?" çipi olur.
    _PRIO = {"yuksek": 0, "high": 0, "oncelikli": 0,
             "normal": 1, "dusuk": 2, "low": 2}
    open_tasks = [t for t in tasks
                  if t.get("status") in ("acik", "suruyor")]
    open_tasks.sort(key=lambda t: (
        0 if t.get("status") == "suruyor" else 1,
        _PRIO.get(str(t.get("priority") or "normal").lower(), 1),
        float(t.get("created_at") or 0)))
    next_task = open_tasks[0] if open_tasks else None

    # Konum riski — kök yol sistem/başka projeye yakınsa not.
    risk_note = None
    try:
        risk_note = _srv.counterpredict.risk_note(
            p["root_path"], pid)
    except Exception:  # noqa: BLE001
        pass

    # Prosedürel bellek — bu projede daha önce başarılı olmuş kalıplar.
    procs = []
    try:
        procs = _srv.procedures.list(project_id=pid, limit=5)
    except Exception:  # noqa: BLE001
        pass

    return {
        "project": p,
        "location": {"class": loc_cls.value, "rule": loc_rule,
                     "risk_note": risk_note},
        "tasks": {
            "items": tasks,
            "open": sum(1 for t in tasks if t["status"] in ("acik", "suruyor")),
            "done": sum(1 for t in tasks if t["status"] == "tamamlandi"),
        },
        "next_task": next_task,
        "memory": mem,
        "files": files,
        "files_total": len(all_entries),
        "journal": recent[-30:],
        "activity": activity,
        "pulse": pulse,
        "hot_files": hot_files,
        "procedures": procs,
        "stats": {
            "total_tasks": len(tasks),
            "memory_entries": len(_srv.memory.recall(pid, limit=500)),
            "journal_entries": len(recent),
        },
    }

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
