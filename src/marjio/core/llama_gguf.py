"""GGUF dosya inceleme yardımcıları — llama_server.py'den ayrıldı (C10).

Saf dosya-sistemi parse'ları: boyut (çok parçalı dosya desteği),
KV metadata gezintisi, KV cache bayt tahmini, MoE bayrağı.
Süreç yaşam döngüsü ve HTTP istemcisi llama_server.py'de kalır;
bu modül bağımlılıksızdır (test edilebilir, yan etkisiz).

`LlamaCppServer._gguf_*` staticmethod'leri buraya delege eder —
mevcut çağrı ve monkeypatch yüzeyi korunur.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def gguf_size_bytes(model_path: str) -> int:
    """GGUF toplam boyutu — çok parçalı dosyalarda (-00001-of-NNNNN)
    kardeş parçaları da toplar."""
    p = Path(model_path)
    total = 0
    m = re.search(r"-of-\d+\.gguf$", p.name, re.IGNORECASE)
    if m:
        stem = re.sub(r"-\d{5}-of-\d+\.gguf$", "", p.name,
                      flags=re.IGNORECASE)
        seen = set()
        for sib in p.parent.glob(stem + "-*-of-*.gguf"):
            try:
                rp = sib.resolve()
                if rp in seen:
                    continue
                seen.add(rp)
                total += sib.stat().st_size
            except OSError:
                pass
        return total
    return p.stat().st_size if p.exists() else 0


def gguf_kv_scan(f, n_kv: int) -> dict:
    """Açık GGUF dosyasında KV metadata'sını gezer; kanonik
    llama.* skaler değerleri döndürür (block_count, head_count_kv,
    key_length). STRING/ARRAY değerleri güvenle atlanır."""
    import struct
    canon = {".block_count": "llama.block_count",
             ".head_count_kv": "llama.attention.head_count_kv",
             ".key_length": "llama.attention.key_length"}
    suffixes = tuple(canon)
    found = {}
    for _ in range(min(n_kv, 400)):
        klen = struct.unpack("<Q", f.read(8))[0]
        key = f.read(klen).decode("utf-8", "replace")
        vtype = struct.unpack("<I", f.read(4))[0]
        # temel skaler tip boyutları (GGUF tip kodları)
        sz = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4,
              7: 1, 10: 8, 11: 8, 12: 8}.get(vtype)
        if sz is None and vtype not in (8, 9):
            break
        # GGUF: 8=STRING (u64+bayt), 9=ARRAY — ikisini de atla
        if vtype == 8:
            slen = struct.unpack("<Q", f.read(8))[0]
            f.seek(min(slen, 1 << 30), 1)
            continue
        # GGUF ARRAY: önce u32 eleman tipi, sonra u64 adet
        # (tersi değil — doğrulandı: etype=8 STRING önce gelir)
        if vtype == 9:
            etype = struct.unpack("<I", f.read(4))[0]
            alen = struct.unpack("<Q", f.read(8))[0]
            if etype == 8:   # string dizisi — eleman başına
                for _s in range(min(alen, 2_000_000)):
                    sl = struct.unpack("<Q", f.read(8))[0]
                    f.seek(min(sl, 1 << 30), 1)
                continue
            esz = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4,
                   6: 4, 7: 1, 10: 8, 11: 8, 12: 8}.get(etype)
            if esz is None or alen > 10_000_000:
                break
            f.seek(esz * alen, 1)
            continue
        hit = next((canon[s] for s in suffixes
                    if key.endswith(s)), None)
        if hit:
            if vtype in (4, 5, 6):      # u32/i32/f32
                found[hit] = struct.unpack(
                    "<I", f.read(4))[0]
            elif vtype in (10, 11, 12):  # u64/i64/f64
                found[hit] = struct.unpack(
                    "<Q", f.read(8))[0]
            else:
                f.read(sz)
            continue
        f.seek(sz, 1)
    return found


def gguf_inspect(model_path: str, ctx_size: int) -> dict[str, Any]:
    """Tek dosya açılışında GGUF header özeti: KV tahmini +
    block_count + MoE bayrağı. `manager_report` gibi çok
    sorgulu tüketiciler için 3 ayrı parse'ı birleştirir."""
    out = {"kv_bytes": 0, "block_count": None, "is_moe": False}
    fallback = int(max(ctx_size, 1) * 0.6 * 1024 * 1024)
    try:
        import struct
        with open(model_path, "rb") as f:
            head = f.read(4 * 1024 * 1024)
            out["is_moe"] = b"expert_count" in head
            f.seek(0)
            if f.read(4) != b"GGUF":
                out["kv_bytes"] = fallback
                return out
            _ver, _nt, n_kv = struct.unpack("<IQQ", f.read(20))
            found = gguf_kv_scan(f, n_kv)
            layers = found.get("llama.block_count")
            kv_h = found.get("llama.attention.head_count_kv")
            klen_ = found.get("llama.attention.key_length")
            out["block_count"] = int(layers) if layers else None
            if layers and kv_h and klen_:
                out["kv_bytes"] = int(
                    layers * kv_h * klen_ * max(ctx_size, 1)
                    * 2 * 2)
            else:
                out["kv_bytes"] = fallback
    except Exception:
        out["kv_bytes"] = fallback
    return out


def gguf_kv_bytes(model_path: str, ctx_size: int) -> int:
    """GGUF header'ından KV cache tahmini (bayt, f16 varsayımı).

    llama.cpp KV düzeni: block_count × head_count_kv × key_length
    × ctx × 2 (K+V) × 2 byte. Metadata okunamazsa kaba üst sınır
    (~0.6 MB/token) döner — büyük modellerde güvenli tarafta kalır.
    """
    try:
        import struct
        with open(model_path, "rb") as f:
            if f.read(4) != b"GGUF":
                return 0
            _ver, n_tensors, n_kv = struct.unpack("<IQQ", f.read(20))
            found = gguf_kv_scan(f, n_kv)
            layers = found.get("llama.block_count")
            kv_h = found.get("llama.attention.head_count_kv")
            klen_ = found.get("llama.attention.key_length")
            if layers and kv_h and klen_:
                return int(layers * kv_h * klen_ * max(ctx_size, 1)
                           * 2 * 2)
    except Exception:
        pass
    # Güvenli üst sınır: ~0.6 MB/token (64k ctx → ~38 GB tavan)
    return int(max(ctx_size, 1) * 0.6 * 1024 * 1024)


def gguf_is_moe(model_path: str) -> bool:
    """GGUF header'ında expert_count metadata'sı varsa MoE'dir.

    MoE'lerde ağırlıkların büyük kısmı uzman (expert) katmanlarındadır;
    --cpu-moe ile bunlar CPU/RAM'de tutulup VRAM dramatik rahatlar.
    Header'ı parse etmek yerine ilk 4MB'ta byte-araması yapılır —
    'expert_count' yalnızca metadata'da geçer, tensor adlarında yok.
    """
    try:
        with open(model_path, "rb") as f:
            head = f.read(4 * 1024 * 1024)
        return b"expert_count" in head
    except OSError:
        return False
