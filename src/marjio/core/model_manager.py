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

from pathlib import Path
from typing import Any

from .models import LlamaCppServer, ModelRecord

OVERHEAD_MB = 2048          # runtime + CUDA context + fragmentation
VRAM_HEADROOM = 0.85        # boş VRAM'in en fazla %85'i modele
RAM_HEADROOM = 0.90         # boş RAM+VRAM'in en fazla %90'ı


def plan_model(model_path: str, *, ctx_size: int = 8192,
               vram_free_mb: int | None = None,
               ram_free_mb: int | None = None) -> dict[str, Any]:
    """Tek model için kaynak yerleşim planı."""
    path = str(model_path)
    size_b = LlamaCppServer._gguf_size_bytes(path)
    size_mb = int(size_b / (1024 * 1024))
    # Tek dosya açılışı: KV tahmini + MoE + katman sayısı
    info = LlamaCppServer._gguf_inspect(path, ctx_size)
    kv_mb = int(info["kv_bytes"] / (1024 * 1024))
    moe = bool(info["is_moe"])
    layers = info["block_count"]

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
                   loaded_path: str | None = None,
                   bench: dict | None = None) -> dict[str, Any]:
    """Tüm envanter için plan raporu (UI + API ortak).

    `bench`: model_id -> tok_s haritası (routing.bench_tok_s ile
    beslenir) — kartlarda "ölçülmüş hız" rozeti için."""
    bench = bench or {}
    items = []
    for rec in models_all:
        if rec.backend != "gguf":
            reason = ("Ollama kaydı — ollama/* endpoint'leriyle "
                      "yönetilir" if rec.backend == "ollama"
                      else "GGUF değil")
            items.append({"id": rec.id, "name": rec.name,
                          "alias": getattr(rec, "alias", ""),
                          "enabled": rec.enabled, "backend": rec.backend,
                          "profile": rec.profile,
                          "verdict": "dis", "reason": reason})
            continue
        st = rec.status_info()
        if st["state"] != "ready":
            items.append({"id": rec.id, "name": rec.name,
                          "alias": getattr(rec, "alias", ""),
                          "enabled": rec.enabled, "backend": "gguf",
                          "verdict": "dis", "state": st["state"],
                          "missing_reason": st["missing_reason"],
                          "reason": f"pasif — {st['missing_reason']}"})
            continue
        p = plan_model(rec.path, ctx_size=ctx_size)
        p.update({"id": rec.id, "name": rec.name,
                  "alias": getattr(rec, "alias", ""),
                  "enabled": rec.enabled, "profile": rec.profile,
                  "backend": "gguf",
                  "active": rec.id == active_id,
                  "loaded": bool(loaded_path) and
                            Path(loaded_path).name == Path(rec.path).name,
                  "bench_tok_s": bench.get(str(rec.id))})
        items.append(p)
    # Sıralama: hazır→pasif, aktif→yüklü→diğer, verdict, isim.
    _VO = {"tam_gpu": 0, "cpu_moe": 1, "kismi_gpu": 2, "cpu": 3,
           "bilinmiyor": 4, "dis": 5}

    def _rank(m: dict) -> tuple:
        dead = 1 if (m.get("state") and m.get("state") != "ready") else 0
        return (dead,
                0 if m.get("active") else 1 if m.get("loaded") else 2,
                _VO.get(m.get("verdict"), 9),
                str(m.get("name") or m.get("id") or "").lower())

    items.sort(key=_rank)
    return {"ctx_size": ctx_size, "items": items,
            "vram_free_mb": LlamaCppServer._free_vram_mb(),
            "ram_free_mb": LlamaCppServer._free_ram_mb()}
