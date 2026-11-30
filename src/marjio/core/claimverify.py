"""İddia↔gerçeklik doğrulaması — dosya sistemi ground-truth katmanı.

donendiff/agenttrueup tarzı: modelin 'X oluşturdum' dediği isimler
bu turdaki araç çıktılarıyla eşleşmese bile diskte var olabilir
(önceki turda yazılmış olabilir) — ya da hiç var olmayabilir
(halüsinasyon). Verdict'ler:

- ``exists``    — dosya diskte var (bu turda yazıldığı kanıtlı
                  değil ama iddia tümüyle uydurma değil)
- ``missing``   — diskte YOK → iddia çürütüldü (CONTRADICTED)
- ``unresolved``— yol mutlak değil + proje kökü bilinmiyor →
                  karar verilemez
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_ABS_RE = re.compile(r"^(?:[a-zA-Z]:[\\/]|/|~[\\/])")
# Yalnızca dosya gibi görünen iddialar çözülür — 'roadmap', 'plan'
# gibi uzantısız soyut isimler fs kontrolüne girmez.
_FILEISH_RE = re.compile(r"\.[a-zA-Z0-9]{1,8}$")


def claim_path(claim: str, fs_root: str) -> Path | None:
    """İddia adını dosya sisteminde çözülecek Path'e çevirir.

    Mutlak yol (C:\\..., /..., ~...) doğrudan; göreli isim fs_root
    altına bağlanır. Dosya-olmayan isimlerde None döner."""
    c = str(claim or "").strip().strip("`'\".,;:!?")
    if not c:
        return None
    if _ABS_RE.match(c):
        return Path(c).expanduser()
    if not fs_root:
        return None
    # 'klasor\\dosya.md' veya uzantılı isim → proje kökü altında çöz.
    # 'roadmap', 'plan' gibi soyut uzantısız isimler fs kontrolüne
    # girmez — yanlış 'missing' üretmemek için.
    if "\\" in c or "/" in c or _FILEISH_RE.search(c):
        return Path(fs_root) / c
    return None


def verdicts(claims: list[str], fs_root: str) -> dict[str, str]:
    """Her iddia için exists/missing/unresolved döner."""
    out: dict[str, str] = {}
    for c in claims:
        try:
            p = claim_path(c, fs_root)
        except Exception:
            out[c] = "unresolved"
            continue
        if p is None:
            out[c] = "unresolved"
            continue
        try:
            # Göreli çözülen yollar proje kökü dışında kaçmasın —
            # iddia metni keyfi mutlak yol içerebilir, o zaten
            # _ABS_RE ile direkt kontrol edilir (kullanıcının kendi
            # iddiası, guard değil — salt-okunur exists() çağrısı).
            out[c] = "exists" if p.exists() else "missing"
        except OSError:
            out[c] = "unresolved"
    return out
