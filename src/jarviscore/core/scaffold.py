"""Proje iskele üretimi (scaffolding).

Proje "oluşturma" yalnızca kayıt değil, diskte gerçek bir başlangıç
alanı demektir (docs/15): klasör, README, .gitignore, src/tests yapısı,
başlangıç görevleri ve mümkünse Git deposu. Tüm dosya yazımları
ToolLayer üzerinden geçer; böylece politika kapısı, diff ve günlük
her zaman işler. Git kurulu değilse bu adım atlanır ve raporlanır —
sistem git'i sessizce varsaymaz.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from jarviscore.core.tools import ToolLayer

STARTER_TASKS = [
    ("Gereksinim ve başarı ölçütlerini netleştir", "yuksek"),
    ("Proje yapısını ve teknoloji seçimlerini belirle", "normal"),
    ("İlk çalışan kod iskeletini üret", "normal"),
]


def _git_available() -> bool:
    return shutil.which("git") is not None


def _readme(name: str, description: str) -> str:
    desc = description.strip() or "(henüz açıklama girilmedi)"
    return f"""# {name}

{desc}

## Durum

Bu proje JarvisCore tarafından oluşturuldu.
Oluşturulma: {time.strftime('%Y-%m-%d %H:%M')}

## Yapı

- `src/` — kaynak kod
- `tests/` — testler
- `docs/` — proje dokümanları
"""


GITIGNORE = """__pycache__/
*.py[cod]
.venv/
venv/
node_modules/
.env
*.log
.DS_Store
Thumbs.db
"""


def scaffold_project(tools: ToolLayer, root: str, name: str,
                     description: str = "") -> dict[str, Any]:
    """Kök klasörde proje iskeleti üretir. Sonuç raporu döndürür."""
    report: dict[str, Any] = {
        "root": root, "created": [], "skipped": [], "errors": [],
        "git_init": None,
    }
    root_path = Path(root)

    try:
        root_path.mkdir(parents=True, exist_ok=True)
        report["created"].append(str(root_path))
    except OSError as e:
        report["errors"].append(f"Klasör oluşturulamadı: {e}")
        return report

    files = {
        "README.md": _readme(name, description),
        ".gitignore": GITIGNORE,
        "src/.gitkeep": "",
        "tests/.gitkeep": "",
        "docs/.gitkeep": "",
    }
    for rel, content in files.items():
        target = root_path / rel
        # .gitkeep dosyaları için parent mkdir gerekli — write_file halleder
        res = tools.write_file(str(target), content)
        if res.ok:
            report["created"].append(str(target))
        else:
            report["errors"].append(f"{rel}: {res.data.get('error', res.data)}")

    # Git deposu — varsa init, yoksa açıkça raporla
    if _git_available():
        try:
            proc = subprocess.run(
                ["git", "init"], cwd=str(root_path),
                capture_output=True, text=True, timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            report["git_init"] = proc.returncode == 0
            if proc.returncode != 0:
                report["errors"].append(f"git init: {proc.stderr.strip()}")
        except (OSError, subprocess.SubprocessError) as e:
            report["git_init"] = False
            report["errors"].append(f"git init: {e}")
    else:
        report["git_init"] = None
        report["skipped"].append("git-init (git kurulu değil)")

    return report


def starter_tasks() -> list[tuple[str, str]]:
    return list(STARTER_TASKS)
