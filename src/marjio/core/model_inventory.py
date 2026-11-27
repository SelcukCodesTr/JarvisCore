"""Yerel model envanteri: ModelRecord + ModelInventory.

Faz C3 kapsaminda models.py'den ayrildi.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ModelRecord:
    id: str
    name: str
    path: str
    size_bytes: int = 0
    format: str = "gguf"
    license: str = "unknown"
    tasks: list[str] = field(default_factory=lambda: ["chat"])
    enabled: bool = False
    source: str = "manual"          # manual | scanned | user-approved
    backend: str = "gguf"           # gguf (dosya) | ollama (ollama servisi)
    runtime_ref: str = ""           # ollama://model:tag gibi çalışma zamanı kimliği
    profile: str = "dengeli"        # hizli | dengeli | derin | izole
    ctx_size: int = 0               # 0 = global models.ctx_size;
                                    # >0 ise model-bazlı bağlam boyutu
                                    # (büyük KV'li mimarilerde preflight
                                    # taşmasını önler — Inkling 64k'da
                                    # ~38GB KV istiyor)
    notes: str = ""
    added_at: float = field(default_factory=time.time)
    last_benchmark: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ModelInventory:
    """Kullanıcı onaylı model kayıtlarının kalıcı deposu."""

    _SCAN_TTL = 120.0  # sn — E:\\ gibi yavaş disklerde rglob saniyeler
                       # sürer; /api/models her panel açılışında çağırır

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._save([])
        self._scan_cache: dict[tuple, tuple[float, list]] = {}
        self._scan_dir_cache: dict[tuple, tuple[float, list]] = {}

    def _load(self) -> list[dict[str, Any]]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []

    def _save(self, records: list[dict[str, Any]]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)

    def all(self, *, enabled_only: bool = False) -> list[ModelRecord]:
        out = []
        for r in self._load():
            rec = ModelRecord(**{k: v for k, v in r.items()
                                 if k in ModelRecord.__dataclass_fields__})
            if enabled_only and not rec.enabled:
                continue
            out.append(rec)
        return out

    def get(self, model_id: str) -> ModelRecord | None:
        for rec in self.all():
            if rec.id == model_id:
                return rec
        return None

    def add(self, name: str, path: str, *, license: str = "unknown",
            tasks: list[str] | None = None, source: str = "manual",
            notes: str = "", size_bytes: int | None = None,
            backend: str = "gguf", runtime_ref: str = "") -> ModelRecord:
        p = Path(path)
        size = (p.stat().st_size if p.exists() and p.is_file()
                else (size_bytes or 0))
        rec = ModelRecord(
            id=Path(name).stem.lower().replace(" ", "-")[:40] or "model",
            name=name, path=str(p) if backend == "gguf" else path,
            size_bytes=size,
            format=p.suffix.lstrip(".").lower() or "gguf",
            license=license, tasks=tasks or ["chat"],
            source=source, notes=notes, backend=backend,
            runtime_ref=runtime_ref,
        )
        records = [r for r in self._load() if r.get("id") != rec.id]
        records.append(rec.to_dict())
        self._save(records)
        return rec

    def set_enabled(self, model_id: str, enabled: bool) -> bool:
        records = self._load()
        found = False
        for r in records:
            if r.get("id") == model_id:
                r["enabled"] = enabled
                found = True
        if found:
            self._save(records)
        return found

    def remove(self, model_id: str) -> bool:
        records = self._load()
        new = [r for r in records if r.get("id") != model_id]
        if len(new) == len(records):
            return False
        self._save(new)
        return True

    # Üst/dizin başına tarama önbelleği — /api/models/scan ve
    # 'extra' parametresi scan_roots dışında kalır, büyük klasörlerde
    # her tıklama tam ağacı yeniden geziyordu.
    _SCAN_DIR_TTL = 120.0
    # keyfi klasör taramasında patolojik ağaca karşı üst sınır
    # (dosya ziyareti). GGUF kökleri bunun çok altında kalır.
    _SCAN_MAX_VISITS = 200_000

    def scan_directory(self, directory: Path | str, *,
                       license: str = "unknown",
                       refresh: bool = False) -> list[ModelRecord]:
        """GGUF dosyalarını tarar; kayıt EKLEMEZ, sadece öneri listesi döner.

        docs/06: tarama rapor üretir; ekleme kullanıcı onayı gerektirir.
        Sonuçlar _SCAN_DIR_TTL süresince önbelleklenir; refresh=True atlar.
        """
        root = Path(directory)
        if not root.is_dir():
            return []
        key = (str(root), license)
        ent = self._scan_dir_cache.get(key)
        if not refresh and ent and time.time() - ent[0] < self._SCAN_DIR_TTL:
            return ent[1]
        import os
        import re
        shard_re = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
        found: list[ModelRecord] = []
        visits = 0
        truncated = False
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                visits += 1
                if visits > self._SCAN_MAX_VISITS:
                    truncated = True
                    break
                if not fn.lower().endswith(".gguf"):
                    continue
                if fn.lower().startswith(("mmproj", "mmproj-")):
                    continue          # vision projector — model değil
                p = Path(dirpath) / fn
                m = shard_re.search(fn)
                if m and m.group(1) != "00001":
                    continue          # shard'lar tek kayıt: 00001 temsil eder
                size = p.stat().st_size
                if m:
                    # Toplam boyut = aynı öneke sahip tüm shard'lar
                    prefix = fn[:m.start()]
                    total = sum(f.stat().st_size
                                for f in p.parent.glob(prefix + "*.gguf"))
                    size = total or size
                found.append(ModelRecord(
                    id=p.stem.lower().replace(" ", "-")[:40],
                    name=p.stem, path=str(p), size_bytes=size,
                    format="gguf", license=license, source="scanned",
                ))
            if truncated:
                break
        self._scan_dir_cache[key] = (time.time(), found)
        return found

    def scan_roots(self, roots: list[str], *,
                   license: str = "unknown",
                   refresh: bool = False) -> list[ModelRecord]:
        """Birden çok model kökünü tarar (NVMe + harici disk).

        Sonuçlar _SCAN_TTL süresince önbelleklenir — yavaş sürücülerde
        tekrarlı rglob UI'ı kilitler. refresh=True önbelleği atlar."""
        key = (tuple(str(r) for r in roots), license)
        ent = self._scan_cache.get(key)
        if not refresh and ent and time.time() - ent[0] < self._SCAN_TTL:
            return ent[1]
        out: list[ModelRecord] = []
        for r in roots:
            out.extend(self.scan_directory(r, license=license,
                                           refresh=refresh))
        self._scan_cache[key] = (time.time(), out)
        return out
