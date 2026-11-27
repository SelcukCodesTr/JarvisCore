"""Karşı-öngörü — risk uyarıları (v1).

İki basit sinyal:
1. **Yol→proje sahipliği**: journal'daki file_change kayıtlarından
   hangi yolun hangi projeye ait olduğu öğrenilir (workspace
   root_path önekiyle). Kullanıcı başka projenin dosya yolunu
   verdiğinde "bu yol X projesine ait" uyarısı üretilir.
2. **Sistem dizini koruması**: C:\\Windows, Program Files gibi
   proje dışı kritik öneklere yazma/silme niyetinde dikkat notu.

Sonuç `risk_note()` ile prompt'a tek satır olarak enjekte edilir —
model kullanıcıyı doğal dille uyarır. Öğrenme journal taramasından
türer; ayrı kalıcı dosya yok (60sn cache).
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

_PATH_RE = re.compile(r"[A-Za-z]:[\\/][^\s\"'`<>|*?]+")
_CACHE_TTL = 60.0
_cache: dict[str, Any] = {"t": 0.0, "path_proj": {}, "roots": []}

# Proje sahipliği hiç öğrenilememiş olsa bile riskli sayılan önekler
_SENSITIVE = [
    (r"c:\\windows", "Windows sistem dizini"),
    (r"c:\\program files", "Program Files"),
    (r"c:\\programdata", "ProgramData"),
    (r"c:\\users\\[^\\]+\\appdata", "AppData"),
]


def _projects() -> list[dict]:
    """Workspace kayıtları — [{id,name,root}] kök yol normalize."""
    try:
        from . import agentruns as _ar  # noqa: PLC0415
        from .workspace import WorkspaceRegistry  # noqa: PLC0415
        reg = WorkspaceRegistry(_ar.DATA / "workspaces.json")
        out = []
        for p in reg.list_projects():
            root = p.get("root_path")
            if root:
                out.append({"id": p.get("id"), "name": p.get("name") or p.get("id"),
                            "root": str(Path(root)).lower().rstrip("\\/")})
        return out
    except Exception:
        return []


def _learn() -> dict[str, Any]:
    """Journal dosya değişikliklerinden yol→proje sayımı (cache'li)."""
    now = time.time()
    if now - _cache["t"] < _CACHE_TTL:
        return _cache
    projects = _projects()
    path_proj: dict[str, dict[str, int]] = {}
    try:
        from . import agentruns as _ar  # noqa: PLC0415
        from .journal import Journal  # noqa: PLC0415
        j = Journal(_ar.DATA / "journal.jsonl")
        for e in j.tail(8000):
            if e.get("kind") != "file_change":
                continue
            path = str((e.get("data") or {}).get("path") or "")
            if not path:
                continue
            lp = path.lower().rstrip("\\/")
            # Yol hangi proje kökünün altında?
            for pr in projects:
                if lp.startswith(pr["root"] + "\\") or lp == pr["root"]:
                    slot = path_proj.setdefault(lp, {})
                    slot[pr["id"]] = slot.get(pr["id"], 0) + 1
                    break
    except Exception:
        pass
    _cache.update({"t": now, "path_proj": path_proj,
                   "roots": projects})
    return _cache


def _owner(path: str) -> dict | None:
    """Yolun ait olduğu projeyi bul (en uzun kök öneki)."""
    lp = path.lower().rstrip("\\/")
    best = None
    for pr in _learn()["roots"]:
        root = pr["root"]
        if lp.startswith(root + "\\") or lp == root:
            if best is None or len(root) > len(best["root"]):
                best = pr
    return best


def risk_note(message: str, project_id: str | None = None) -> str | None:
    """Mesajdaki dosya yolları için risk notu — en fazla 2 uyarı."""
    paths = _PATH_RE.findall(message or "")
    if not paths:
        return None
    warns: list[str] = []
    seen: set[str] = set()
    for raw in paths[:6]:
        p = raw.rstrip(".,;:!?")
        key = p.lower()
        if key in seen:
            continue
        seen.add(key)
        owner = _owner(p)
        if owner and project_id and owner["id"] != project_id:
            warns.append(
                f"`{p}` '{owner['name']}' projesine ait görünüyor "
                f"(aktif proje farklı) — yanlış dosyaya dokunma")
        elif owner and not project_id:
            warns.append(f"`{p}` '{owner['name']}' projesine ait")
        else:
            for pat, label in _SENSITIVE:
                if re.search(pat, key):
                    warns.append(f"`{p}` {label} altında — "
                                 "değişiklik riskli, dikkatli ol")
                    break
        if len(warns) >= 2:
            break
    if not warns:
        return None
    return ("Karşı-öngörü: " + "; ".join(warns)
            + ". Kullanıcıyı bu riskten doğal dille uyar.")
