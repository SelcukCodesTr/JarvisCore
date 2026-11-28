"""P1 — ilk çalıştırma bayrağı ve yedekleme hatırlatıcısı (P5).

`data/` altında küçük bayrak dosyaları tutulur; kullanıcı verisi silinmez,
yalnızca var/yok bilgisi yazılır.
"""

from __future__ import annotations

import time
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel


router = APIRouter()


def _flags_dir() -> Path:
    data = getattr(_srv, "DATA", None)
    if data is None:
        data = Path(__file__).resolve().parents[4] / "data"
    p = Path(data) / "flags"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _flag(name: str) -> Path:
    return _flags_dir() / f"{name}.json"


def _read(name: str) -> dict:
    import json
    try:
        return json.loads(_flag(name).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write(name: str, value: dict) -> dict:
    import json
    p = _flag(name)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(p)
    return value


class BackupFlagIn(BaseModel):
    interval_days: int = 7


@router.get("/api/first-run")
def first_run_status():
    """İlk çalıştırma tamamlandı mı + yedekleme önerisi gerekli mi?"""
    fr = _read("first_run_done")
    bk = _read("backup_reminder")
    data = Path(getattr(_srv, "DATA", Path("data")))
    has_backup = bool(list((data / "backups").glob("*.zip"))) \
        if (data / "backups").exists() else False
    return {
        "done": bool(fr.get("done")),
        "finished_at": fr.get("ts"),
        "backup_suggested": bool(bk.get("suggested")),
        "backup_done": has_backup,
        "need_backup_reminder": not bk.get("dismissed") and not has_backup,
    }


@router.post("/api/first-run/done")
def first_run_done():
    """P1 sihirbazı tamamlandı bayrağı."""
    return _write("first_run_done", {"done": True, "ts": time.time()})


@router.post("/api/first-run/backup/suggested")
def backup_suggested():
    """P5 — yedekleme önerisi gösterildi (mevcut bayraklar korunur)."""
    cur = _read("backup_reminder")
    cur.update({"suggested": True, "ts": time.time()})
    return _write("backup_reminder", cur)


@router.post("/api/first-run/backup/dismissed")
def backup_dismissed(body: BackupFlagIn | None = None):
    """P5 — kullanıcı öneriyi kapattı (30 gün sonra yeniden sorulabilir)."""
    cur = _read("backup_reminder")
    cur.update({"dismissed": True, "ts": time.time(),
                "interval_days": (body.interval_days if body else 7)})
    return _write("backup_reminder", cur)


class OnboardProfileIn(BaseModel):
    name: str = ""
    role: str = ""
    tone: str = ""


@router.post("/api/onboarding/profile")
def onboarding_profile(body: OnboardProfileIn):
    """Sihirbaz kişisel adımı — ad/rol/üslup tercihini persona'ya
    kalıcı bilgi olarak yazar (hatirla akışıyla aynı depo)."""
    learned = []
    name = " ".join((body.name or "").split())[:80]
    role = " ".join((body.role or "").split())[:120]
    tone = (body.tone or "").strip().lower()[:40]
    if name:
        _srv.persona.learn("user", "ad", name,
                           source="onboarding", confidence=0.9)
        learned.append("ad")
    if role:
        _srv.persona.learn("user", "rol", role,
                           source="onboarding", confidence=0.8)
        learned.append("rol")
    tone_map = {"samimi": "samimi ve sıcak",
                "resmi": "resmi ve ölçülü",
                "kisa": "kısa ve net",
                "detayli": "detaylı ve açıklayıcı"}
    if tone in tone_map:
        _srv.persona.learn(
            "user", "tercih",
            f"İletişim üslubum {tone_map[tone]} olsun",
            source="onboarding", confidence=0.8)
        learned.append("üs lup")
    _srv.journal.append(
        "system", "Onboarding profil adımı",
        data={"learned": learned, "name": bool(name)})
    return {"ok": True, "learned": learned}


# --- satış demosu ---------------------------------------------------------

@router.get("/api/demo")
def demo_status():
    """Demo adımları + çalışma durumu (sır/secret içermez)."""
    from marjio.core import demo  # noqa: PLC0415
    return demo.status()


@router.post("/api/demo/run")
def demo_run():
    """Demo konuşması açar; adımlar arka planda gerçek hatta işlenir."""
    from marjio.core import demo  # noqa: PLC0415
    res = demo.start()
    _srv.journal.append("system", "Satış demosu başlatıldı",
                        data={"conversation_id": res.get(
                            "conversation_id")})
    return res

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
