"""Web şablon kütüphanesi endpoint'leri — data/templates altındaki
hazır HTML5 UP / Start Bootstrap şablonlarını listeler ve proje
köküne tek çağrıyla kurar."""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()

_TEMPLATES_DIR = Path(__file__).resolve().parents[5] / "data" / "templates"

# Katalog meta verisi — README.md ile senkron tutulur.
_META = {
    "story": ("Temiz editorial, sol menü", "blog, dergi, içerik sitesi"),
    "phantom": ("Koyu, büyük tipografi", "modern portfolyo, ajans"),
    "dimension": ("Sol sidebar navigasyon", "dokümantasyon, çok sayfalı site"),
    "hyperspace": ("Koyu, neon vurgular", "teknoloji, SaaS, ürün sayfası"),
    "spectral": ("Minimal, bol boşluk", "tek sayfa tanıtım, kişisel site"),
    "identity": ("Tek sayfa, sidebar", "portfolyo, CV, ürün vitrini"),
    "landed": ("Görsel ağırlıklı, parallax", "foto portfolyo, ajans"),
    "directive": ("Cesur tipografi, grid", "tasarım ajansı, stüdyo"),
    "eventually": ("Tipografi odaklı, sade", "yazı, makale arşivi"),
    "alpha": ("Sidebar'lı portfolyo", "kişisel site, portfolyo"),
    "big-picture": ("Tam ekran hero görsel", "ürün lansmanı, kampanya"),
    "escape-velocity": ("Koyu minimal", "modern SaaS, ürün sayfası"),
    "bootstrap/creative": ("Koyu hero, gradient", "kreatif portfolyo, ajans"),
    "bootstrap/modern-business": ("Kurumsal, temiz grid", "şirket tanıtım, hizmet"),
    "bootstrap/freelancer": ("Bootstrap portfolyo", "serbest çalışan, portfolyo"),
    "bootstrap/resume": ("CV/biyografi odaklı", "özgeçmiş, kişisel sayfa"),
}


def _scan() -> list[dict]:
    out: list[dict] = []
    if not _TEMPLATES_DIR.is_dir():
        return out
    for tid, (desc, use) in _META.items():
        d = _TEMPLATES_DIR / tid
        if not d.is_dir():
            continue
        pages = sorted(p.name for p in d.glob("*.html"))
        out.append({
            "id": tid,
            "title": tid.split("/")[-1].replace("-", " ").title(),
            "source": "bootstrap" if tid.startswith("bootstrap/") else "html5up",
            "desc": desc,
            "use": use,
            "pages": len(pages),
            "index": "index.html" if (d / "index.html").exists() else "",
        })
    return out


def _template_dir(tid: str) -> Path | None:
    """tid'i katalogla doğrular — path traversal'e karşı."""
    if not tid or ".." in tid or tid.startswith(("/", "\\")):
        return None
    d = (_TEMPLATES_DIR / tid).resolve()
    try:
        d.relative_to(_TEMPLATES_DIR.resolve())
    except ValueError:
        return None
    return d if d.is_dir() else None


@router.get("/api/templates")
def templates_list():
    return {"templates": _scan(),
            "dir": str(_TEMPLATES_DIR)}


class TemplateInstallIn(BaseModel):
    project_id: str = ""
    target_dir: str = ""
    name: str = ""          # hedef klasör adı (varsayılan: şablon adı)


@router.post("/api/templates/{tid:path}/install")
def templates_install(tid: str, body: TemplateInstallIn):
    src = _template_dir(tid)
    if src is None:
        raise HTTPException(404, "şablon bulunamadı")
    # Hedef: proje kökü > target_dir (proje içi alt dizin) > ret
    dest_root = ""
    if body.project_id:
        p = _srv.workspaces.get(body.project_id)
        if not p:
            raise HTTPException(404, "proje bulunamadı")
        dest_root = str(p.get("root_path") or "")
    elif body.target_dir:
        dest_root = body.target_dir
    if not dest_root:
        raise HTTPException(400, "project_id veya target_dir gerekli")
    folder = body.name.strip() or tid.split("/")[-1]
    # Klasör adı güvenli olsun — yol ayracı/joker karakter yok.
    folder = "".join(c for c in folder
                     if c.isalnum() or c in "-_.").strip(".") or \
        tid.split("/")[-1]
    dest = Path(dest_root) / folder
    if dest.exists():
        raise HTTPException(409, f"'{dest}' zaten var — önce taşı/sil")
    try:
        shutil.copytree(src, dest)
    except OSError as e:
        raise HTTPException(500, f"kopyalanamadı: {e}") from e
    _srv.journal.append(
        "templates", f"Şablon kuruldu: {tid} → {dest}",
        data={"template": tid, "project_id": body.project_id,
              "path": str(dest)})
    return {"ok": True, "path": str(dest),
            "entry": str(dest / "index.html")}


from marjio.server import app as _srv  # noqa: E402 — tembel import
