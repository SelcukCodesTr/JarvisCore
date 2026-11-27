"""Kod bağımlılık grafiği — Python AST ile import kenarlarını çıkarır.

`build(root)` verilen kök altındaki .py dosyalarını tarar, her dosyanın
içindeki `import x` / `from x import y` ifadelerini çözer ve göreli
kenarlar üretir: {"nodes": [...], "edges": [{"from","to","kind"}]}.

Yalnızca statik analiz — çalıştırma yok, yan etki yok. .venv,
__pycache__, gizli dizinler atlanır.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

_SKIP_DIRS = {".venv", "venv", "__pycache__", ".git", "node_modules",
              ".idea", ".pytest_cache", "dist", "build"}
MAX_FILES = 3000


def _iter_py(root: Path):
    count = 0
    for p in sorted(root.rglob("*.py")):
        if count >= MAX_FILES:
            break
        if any(part in _SKIP_DIRS or part.startswith(".")
               for part in p.parts):
            continue
        count += 1
        yield p


def _resolve_import(mod: str, importer: Path, root: Path) -> str | None:
    """import modülünü dosya yoluna çevirir; çözülemezse None."""
    parts = mod.split(".")
    # Mutlak import: önce kök göreli (src-layout), sonra importer
    # paketine göreli dene.
    for base in (root, importer.parent):
        cand = base.joinpath(*parts)
        for c in (cand.with_suffix(".py"),
                  cand / "__init__.py"):
            if c.exists():
                try:
                    return str(c.resolve().relative_to(root.resolve()))
                except ValueError:
                    return str(c.resolve())
    return None


def build(root: str | Path) -> dict[str, Any]:
    """Kök altındaki .py dosyaları için düğüm+kenar listesi döner."""
    root = Path(root).resolve()
    if not root.is_dir():
        return {"ok": False, "error": f"Klasör yok: {root}"}
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    files = list(_iter_py(root))
    for f in files:
        rel = str(f.relative_to(root))
        nodes[rel] = {"path": rel, "imports": 0}
    for f in files:
        rel = str(f.relative_to(root))
        try:
            tree = ast.parse(f.read_text(encoding="utf-8",
                                         errors="replace"))
        except (SyntaxError, OSError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                targets = [node.module]
            for mod in targets:
                hit = _resolve_import(mod, f, root)
                if hit and hit in nodes:
                    edges.append({"from": rel, "to": hit,
                                  "kind": "import"})
                    nodes[rel]["imports"] += 1
                elif hit:
                    # kök dışı ama çözülen mutlak yol — yine de kenar
                    edges.append({"from": rel, "to": hit,
                                  "kind": "import"})
    # yinelenen kenarları tekille
    seen = set()
    uniq = []
    for e in edges:
        k = (e["from"], e["to"])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return {"ok": True, "root": str(root), "files": len(files),
            "nodes": sorted(nodes.values(), key=lambda n: n["path"]),
            "edges": uniq,
            "truncated": len(files) >= MAX_FILES}
