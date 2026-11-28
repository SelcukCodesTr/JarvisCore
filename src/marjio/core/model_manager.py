"""Model Yöneticisi — her model için kaynak planı hesaplar.

Soru: "Bu model bu makinede nasıl çalışmalı?"
Cevap: ağırlık boyutu + KV cache + overhead vs boş RAM/VRAM →
  - tam_gpu : her şey VRAM'e sığar → -ngl -1
  - cpu_moe  : MoE ve VRAM'e sığmıyor → uzmanlar CPU'da, dikkat GPU'da
  - kismi_gpu: dense model VRAM'e sığmıyor → hesaplanan -ngl N
  - cpu     : RAM'e bile zor sığıyor → yine de denenebilir (preflight karar verir)

Saf hesaplama — hiçbir süreç başlatmaz, dosya indirmez.
"""

from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import Any

from .models import LlamaCppServer, ModelRecord

OVERHEAD_MB = 2048          # runtime + CUDA context + fragmentation
VRAM_HEADROOM = 0.85        # boş VRAM'in en fazla %85'i modele
RAM_HEADROOM = 0.90         # boş RAM+VRAM'in en fazla %90'ı


def _block_count(model_path: str) -> int | None:
    """GGUF metadata'sından transformer katman (block) sayısı."""
    try:
        with open(model_path, "rb") as f:
            if f.read(4) != b"GGUF":
                return None
            _ver, _nt, n_kv = struct.unpack("<IQQ", f.read(20))
            for _ in range(min(n_kv, 400)):
                klen = struct.unpack("<Q", f.read(8))[0]
                key = f.read(klen).decode("utf-8", "replace")
                vtype = struct.unpack("<I", f.read(4))[0]
                if vtype == 8:
                    slen = struct.unpack("<Q", f.read(8))[0]
                    f.seek(min(slen, 1 << 30), 1)
                    continue
                if vtype == 9:
                    etype = struct.unpack("<I", f.read(4))[0]
                    alen = struct.unpack("<Q", f.read(8))[0]
                    if etype == 8:
                        for _s in range(min(alen, 2_000_000)):
                            sl = struct.unpack("<Q", f.read(8))[0]
                            f.seek(min(sl, 1 << 30), 1)
                        continue
                    esz = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4,
                           7: 1, 10: 8, 11: 8, 12: 8}.get(etype)
                    if esz is None or alen > 10_000_000:
                        return None
                    f.seek(esz * alen, 1)
                    continue
                if key.endswith(".block_count") and vtype in (4, 5, 6):
                    return struct.unpack("<I", f.read(4))[0]
                if key.endswith(".block_count") and vtype in (10, 11, 12):
                    return struct.unpack("<Q", f.read(8))[0]
                sz = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4,
                      7: 1, 10: 8, 11: 8, 12: 8}.get(vtype)
                if sz is None:
                    return None
                f.seek(sz, 1)
    except Exception:
        pass
    return None


def plan_model(model_path: str, *, ctx_size: int = 8192,
               vram_free_mb: int | None = None,
               ram_free_mb: int | None = None) -> dict[str, Any]:
    """Tek model için kaynak yerleşim planı."""
    path = str(model_path)
    size_b = LlamaCppServer._gguf_size_bytes(path)
    size_mb = int(size_b / (1024 * 1024))
    kv_b = LlamaCppServer._gguf_kv_bytes(path, ctx_size)
    kv_mb = int(kv_b / (1024 * 1024))
    moe = LlamaCppServer._gguf_is_moe(path)
    layers = _block_count(path)

    if vram_free_mb is None:
        vram_free_mb = LlamaCppServer._free_vram_mb()
    if ram_free_mb is None:
        ram_free_mb = LlamaCppServer._free_ram_mb()

    vram_budget = int((vram_free_mb or 0) * VRAM_HEADROOM)
    avail_mb = int(((ram_free_mb or 0) + (vram_free_mb or 0))
                   * RAM_HEADROOM)
    need_mb = size_mb + kv_mb + int(OVERHEAD_MB / 1)  # MB cinsinden overhead

    plan: dict[str, Any] = {
        "model_mb": size_mb, "kv_mb": kv_mb, "moe": moe,
        "layers": layers, "ctx_size": ctx_size,
        "vram_free_mb": vram_free_mb, "ram_free_mb": ram_free_mb,
        "vram_budget_mb": vram_budget, "avail_mb": avail_mb,
        "need_mb": need_mb,
    }

    if not size_mb:
        plan.update(verdict="bilinmiyor", ngl=None, cpu_moe=False,
                    reason="Dosya boyutu okunamadı")
        return plan

    # 1) Her şey VRAM'e sığıyor mu? (ağırlık + KV'nin VRAM payı)
    if size_mb <= vram_budget:
        plan.update(verdict="tam_gpu", ngl=-1, cpu_moe=False,
                    reason="Model+KV VRAM'e sığıyor — tüm katmanlar GPU'da")
        return plan

    # 2) MoE → uzmanlar CPU'da, geri kalanı GPU'da
    if moe:
        plan.update(verdict="cpu_moe", ngl=-1, cpu_moe=True,
                    reason="MoE: uzman ağırlıklar CPU/RAM'de, "
                           "dikkat katmanları GPU'da")
        return plan

    # 3) Dense model — katman katman böl
    if layers and layers > 0:
        per_layer_mb = max(size_mb / layers, 1)
        kv_per_layer_mb = kv_mb / layers if layers else 0
        # KV cache GPU'da offload edilen katmanlarla birlikte gider —
        # basit yaklaşım: bütçeyi ağırlığa göre katmana böl
        fit_layers = int(vram_budget / max(per_layer_mb
                                           + kv_per_layer_mb, 1))
        fit_layers = max(0, min(layers, fit_layers))
        if fit_layers >= layers:
            plan.update(verdict="tam_gpu", ngl=-1, cpu_moe=False)
        elif fit_layers > 0:
            plan.update(verdict="kismi_gpu", ngl=fit_layers,
                        cpu_moe=False,
                        reason=f"{fit_layers}/{layers} katman GPU'da, "
                               f"geri kalanı RAM'de")
        else:
            plan.update(verdict="cpu", ngl=0, cpu_moe=False,
                        reason="VRAM'e hiçbir katman sığmıyor — CPU")
        return plan

    # Katman sayısı okunamadı — kaba oran
    ratio = vram_budget / max(size_mb, 1)
    if ratio >= 1:
        plan.update(verdict="tam_gpu", ngl=-1, cpu_moe=False)
    else:
        plan.update(verdict="kismi_gpu", ngl=None, cpu_moe=False,
                    reason="Katman sayısı okunamadı — llama.cpp "
                           "otomatik böler")
    return plan


def manager_report(models_all: list[ModelRecord], *,
                   ctx_size: int = 8192,
                   active_id: str | None = None,
                   loaded_path: str | None = None) -> dict[str, Any]:
    """Tüm envanter için plan raporu (UI + API ortak)."""
    items = []
    for rec in models_all:
        if rec.backend != "gguf":
            items.append({"id": rec.id, "name": rec.name,
                          "enabled": rec.enabled, "backend": rec.backend,
                          "verdict": "dis", "reason": "GGUF değil"})
            continue
        st = rec.status_info()
        if st["state"] != "ready":
            items.append({"id": rec.id, "name": rec.name,
                          "enabled": rec.enabled, "backend": "gguf",
                          "verdict": "dis", "state": st["state"],
                          "missing_reason": st["missing_reason"],
                          "reason": f"pasif — {st['missing_reason']}"})
            continue
        p = plan_model(rec.path, ctx_size=ctx_size)
        p.update({"id": rec.id, "name": rec.name,
                  "enabled": rec.enabled, "profile": rec.profile,
                  "backend": "gguf",
                  "active": rec.id == active_id,
                  "loaded": bool(loaded_path) and
                            Path(loaded_path).name == Path(rec.path).name})
        items.append(p)
    return {"ctx_size": ctx_size, "items": items,
            "vram_free_mb": LlamaCppServer._free_vram_mb(),
            "ram_free_mb": LlamaCppServer._free_ram_mb()}
