"""Boyut bazlı dosya rotasyonu — jsonl log'ları ve perf.log için.

`path` `max_bytes` üstüne çıkınca `path.1`'e, o da `path.2`'ye kayar;
en eski `keep`'inci yedek silinir. Aktif dosya her zaman `path`'tir —
okuyucular eski kayıtları `.N` dosyalarında bulur (kayıp yok).
"""

from __future__ import annotations

from pathlib import Path


def rotate_if_big(path: Path | str, max_bytes: int,
                  keep: int = 3) -> bool:
    """Dosya max_bytes üstündeyse kaydırmalı rotasyon yapar.

    Dönen: rotasyon gerçekleştiyse True. Hata sessizce yutulur —
    log rotasyonu ana iş akışını asla bozmamalı.
    """
    p = Path(path)
    try:
        if p.stat().st_size < max_bytes:
            return False
        # en eski yedeği sil, gerisini bir kaydır
        oldest = p.with_name(f"{p.name}.{keep}")
        if oldest.exists():
            oldest.unlink()
        for i in range(keep - 1, 0, -1):
            src = p.with_name(f"{p.name}.{i}")
            if src.exists():
                src.replace(p.with_name(f"{p.name}.{i + 1}"))
        p.replace(p.with_name(f"{p.name}.1"))
        return True
    except OSError:
        return False


def rotated_paths(path: Path | str, keep: int = 3) -> list[Path]:
    """Rotasyonlu kopyaları eskiden yeniye sıralı döndürür (path hariç)."""
    p = Path(path)
    out = []
    for i in range(keep, 0, -1):
        cand = p.with_name(f"{p.name}.{i}")
        if cand.exists():
            out.append(cand)
    return out
