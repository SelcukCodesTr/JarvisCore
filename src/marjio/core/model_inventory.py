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
    alias: str = ""                 # kullanıcı takma adı — /model <alias>
    added_at: float = field(default_factory=time.time)
    last_benchmark: dict[str, Any] | None = None

    def status_info(self) -> dict[str, Any]:
        """Kayıt durumunu hesaplar — dosya envanterde kalsa bile
        diskte yoksa 'pasif' sayılır; neden her zaman yazılır."""
        if self.backend == "gguf":
            p = Path(self.path)
            if not p.exists():
                return {"state": "missing",
                        "missing_reason": f"dosya bulunamadı: {self.path}"}
            missing_shards = self._missing_shards(p)
            if missing_shards:
                return {"state": "incomplete",
                        "missing_reason":
                            "eksik shard'lar: " + ", ".join(missing_shards)}
        if not self.enabled:
            return {"state": "disabled", "missing_reason": "devre dışı"}
        return {"state": "ready", "missing_reason": ""}

    @staticmethod
    def _missing_shards(p: Path) -> list[str]:
        """-0000N-of-0000M.gguf shard setinde eksik parçaları listeler."""
        m = re.search(r"-(\d{5})-of-(\d{5})\.gguf$", p.name,
                      re.IGNORECASE)
        if not m or m.group(1) != "00001":
            return []
        total = int(m.group(2))
        prefix = p.name[:m.start()]
        missing = []
        for i in range(1, total + 1):
            shard = f"{prefix}-{i:05d}-of-{total:05d}.gguf"
            if not (p.parent / shard).exists():
                missing.append(shard)
        return missing

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.update(self.status_info())
        # enabled=false + dosya yok → 'missing' öncelikli görünür
        return d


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
            backend: str = "gguf", runtime_ref: str = "",
            profile: str = "") -> ModelRecord:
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
            profile=profile if profile in
            ("hizli", "dengeli", "derin", "izole") else "dengeli",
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

    def set_alias(self, model_id: str, alias: str) -> bool:
        """Kullanıcı takma adını yazar (boş = temizler)."""
        records = self._load()
        found = False
        for r in records:
            if r.get("id") == model_id:
                r["alias"] = (alias or "").strip()[:60]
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

    # ---------- akıllı tarama önerileri ----------

    _NAME_TASKS = (
        (("coder", "code", "coder-next"), ["kod"], "derin"),
        (("vl", "vision", "omni", "llava"), ["görsel"], "dengeli"),
        (("embed", "bge", "e5"), ["embedding"], "hizli"),
    )

    @staticmethod
    def _suggest(rec_name: str, size_gb: float) -> dict[str, Any]:
        """İsim + boyuttan görev/profil önerisi (deterministik)."""
        low = rec_name.lower()
        tasks: list[str] = []
        profile = "dengeli"
        for keys, ts, prof in ModelInventory._NAME_TASKS:
            if any(k in low for k in keys):
                tasks = list(ts)
                profile = prof
                break
        if not tasks:
            tasks = ["chat"]
            if size_gb >= 70:
                profile = "derin"
            elif size_gb <= 6:
                profile = "hizli"
        return {"tasks": tasks, "profile": profile}

    def annotate_scanned(self, records: list[ModelRecord], *,
                         ram_gb: float = 0.0, vram_gb: float = 0.0,
                         overcommit: bool = False) -> list[dict[str, Any]]:
        """Tarama sonuçlarını envanterle karşılaştırıp zenginleştirir.

        Her kayıt: in_inventory eşleşmesi, shard/fit uyarıları,
        görev+profil önerisi ve tek satırlık 'reason' alır.
        """
        inv = self.all()
        inv_by_path = {os.path.normcase(os.path.abspath(r.path)): r
                       for r in inv if r.backend == "gguf"}
        usable_gb = (ram_gb + vram_gb) * 0.8
        out: list[dict[str, Any]] = []
        for rec in records:
            d = rec.to_dict()
            d["state"] = "scanned"      # öneri — envanter üyesi değil
            d["missing_reason"] = ""
            key = os.path.normcase(os.path.abspath(rec.path))
            hit = inv_by_path.get(key)
            reasons: list[str] = []
            if hit is not None:
                d["in_inventory"] = True
                d["inventory_id"] = hit.id
                ist = hit.status_info()
                if ist["state"] != "ready":
                    reasons.append(f"envanterdeki kayıt {ist['state']}: "
                                   f"{ist['missing_reason']}")
                else:
                    reasons.append("envanterde mevcut")
            else:
                d["in_inventory"] = False
                st = rec.status_info()
                if st["state"] == "incomplete":
                    reasons.append(f"indirme eksik — {st['missing_reason']}")
            size_gb = (rec.size_bytes or 0) / 1e9
            if usable_gb > 0 and size_gb:
                if size_gb > usable_gb:
                    reasons.append(
                        "RAM+VRAM'e sığmaz — " +
                        ("mmap overcommit ile sayfalayarak çalışır "
                         "(yavaş)" if overcommit else
                         "açmak için 'Bellek aşımı serbest' gerekir"))
                elif size_gb > usable_gb * 0.8:
                    reasons.append("bellek sınırında — GPU offload "
                                   "veya düşük ctx önerilir")
            sug = self._suggest(rec.name, size_gb)
            d["suggested_tasks"] = sug["tasks"]
            d["suggested_profile"] = sug["profile"]
            d["reason"] = " · ".join(reasons)
            out.append(d)
        return out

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
