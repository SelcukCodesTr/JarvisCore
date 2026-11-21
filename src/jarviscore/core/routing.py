"""Rol-bazlı model yönlendirme tablosu.

auto_route açıkken her mesaj bir niyet kategorisine ayrılır
(code / deep / vision / light) ve bu tablo o kategori için tercihen
kullanılacak modeli tutar. Boş bırakılan kategori sezgisel
skora düşer (mevcut _route_model davranışı). Kullanıcı UI'dan
veya API'den değiştirebilir — data/routing.json'da saklanır.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
FILE = DATA / "routing.json"

CATEGORIES = ("code", "deep", "vision", "light", "default")


class RoutingTable:
    def __init__(self, path: Path | str = FILE) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, str]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return {k: str(v) for k, v in d.items()
                    if k in CATEGORIES and v}
        except Exception:
            return {}

    def get(self) -> dict[str, str]:
        """kategori -> model id (boş olabilir)."""
        return {c: self._load().get(c, "") for c in CATEGORIES}

    def set(self, category: str, model_id: str) -> bool:
        if category not in CATEGORIES:
            return False
        d = self._load()
        if model_id:
            d[category] = model_id
        else:
            d.pop(category, None)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)
        return True


routing = RoutingTable()
