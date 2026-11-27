"""Error Radar — tur sağlığı skoru (PLAN-3.0 Faz 1).

Her sohbet turunun sonunda dağınık hata sinyallerini tek bir
skorda toplar: parse hatası, doğrulama uyarıları, araç hata
örüntüsü, tekrar yanıt, model retry'ları. Deterministik kurallar —
model kendi sağlığını "hissetmez", sinyallerden hesaplanır.

Skor: "ok" | "warn" | "bad" + neden listesi (UI/journal için).
"""

from __future__ import annotations

import re
from typing import Any

_ERR_RE = re.compile(
    r"hata|error|başarısız|failed|exception|traceback|"
    r"reddedildi|izin yok|not found|bulunamadı", re.I)


def _tool_error_rate(tool_outputs: list | None) -> tuple[int, int]:
    """(hata_çıktısı, toplam_çıktı) — tool_outputs dict listesi."""
    bad = total = 0
    for o in tool_outputs or []:
        txt = ""
        if isinstance(o, dict):
            txt = str(o.get("text") or o.get("output")
                      or o.get("out") or "")
        else:
            txt = str(o)
        if not txt:
            continue
        total += 1
        if _ERR_RE.search(txt[:400]):
            bad += 1
    return bad, total


def health_score(*, reply: str = "", tools: list | None = None,
                 tool_outputs: list | None = None,
                 unparsed_tool_blocks: int = 0,
                 verify_warnings: list | None = None,
                 repeated: bool = False,
                 model_retries: int = 0,
                 overflow_retry: bool = False) -> dict[str, Any]:
    """Tur sağlığını hesapla.

    Döner: {"level": "ok|warn|bad", "score": 0-100,
            "reasons": [kısa Türkçe nedenler]}
    """
    reasons: list[str] = []
    score = 100

    if unparsed_tool_blocks:
        score -= 30 * min(unparsed_tool_blocks, 2)
        reasons.append(f"{unparsed_tool_blocks} parse edilemeyen "
                       "tool bloğu")
    vw = len(verify_warnings or [])
    if vw:
        score -= 15 * min(vw, 3)
        reasons.append(f"{vw} doğrulama uyarısı")
    bad, total = _tool_error_rate(tool_outputs)
    if total and bad / total >= 0.5 and bad >= 2:
        score -= 20
        reasons.append(f"araç çıktılarının {bad}/{total}'i hata "
                       "örüntüsü taşıyor")
    elif bad:
        score -= 5 * min(bad, 3)
        reasons.append(f"{bad} araç çıktısı hata içeriyor")
    if repeated:
        score -= 15
        reasons.append("yanıt bir öncekiyle aynı (tekrar)")
    if model_retries >= 3:
        score -= 15
        reasons.append(f"model {model_retries} kez yeniden denedi")
    elif model_retries:
        score -= 5 * model_retries
    if overflow_retry:
        score -= 10
        reasons.append("bağlam taşması — mesajlar sıkıştırıldı")
    if not (reply or "").strip():
        score -= 40
        reasons.append("boş yanıt")

    score = max(0, score)
    level = "ok" if score >= 85 else ("warn" if score >= 60 else "bad")
    return {"level": level, "score": score, "reasons": reasons[:5]}


_ICON = {"ok": "🟢", "warn": "🟡", "bad": "🔴"}


def badge(health: dict | None) -> str:
    """UI rozeti için kısa metin — sağlıksızsa nedenleri de taşır."""
    if not health or health.get("level") == "ok":
        return ""
    icon = _ICON.get(health.get("level"), "🟡")
    why = "; ".join(health.get("reasons") or [])
    return f"{icon} tur sağlığı {health.get('score')}%" + \
        (f" — {why}" if why else "")
