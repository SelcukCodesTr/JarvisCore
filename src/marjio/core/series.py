"""Medya serileri — karakter/görsel süreklilik takibi.

Kullanıcı "kadın sokaklarda geziyor" serisine başladığında karakterin
sabit tarifini (saç, kıyafet, ayakkabı, cinsiyet) bir kez tanımlar;
bundan sonraki TÜM görsel/video üretimlerinde tarif prompt'a
kilit olarak eklenir — model her seferinde karakteri yeniden
"uydurmaz".

Depo: ``data/series.json`` — küçük JSON kayıt, Qdrant gerektirmez.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
_STORE = DATA / "series.json"


def _fold(s: str) -> str:
    return (s or "").lower().translate(
        str.maketrans("çğıöşüâîû", "cgiosuaiu"))


def _load() -> dict[str, Any]:
    try:
        d = json.loads(_STORE.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("series"), list):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {"series": []}


def _save(d: dict[str, Any]) -> None:
    _STORE.parent.mkdir(parents=True, exist_ok=True)
    _STORE.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                      encoding="utf-8")


def list_series() -> list[dict[str, Any]]:
    return list(_load().get("series") or [])


def get(sid: str) -> dict[str, Any] | None:
    sid = str(sid or "").strip()
    for s in list_series():
        if s.get("id") == sid:
            return s
    return resolve(sid)


def resolve(name: str) -> dict[str, Any] | None:
    """id veya ada göre bul — katlanmış tam eşleşme, sonra içerme."""
    q = _fold(name)
    if not q:
        return None
    best = None
    for s in list_series():
        for cand in (s.get("id"), s.get("name")):
            c = _fold(str(cand or ""))
            if c and c == q:
                return s
            if c and q in c and (best is None or len(c) < len(_fold(str(best.get("name"))))):
                best = s
    return best


def create(name: str, character: str, *, ref_image: str = "",
           image_seed: int | None = None,
           image_denoise: float | None = None) -> dict[str, Any]:
    """Yeni seri kaydı; aynı adlı varsa günceller."""
    name = str(name or "").strip()[:80]
    if not name:
        raise ValueError("seri adı gerekli")
    d = _load()
    for s in d["series"]:
        if _fold(s.get("name")) == _fold(name):
            s.update({"character": str(character or "")[:2000],
                      "ref_image": str(ref_image or ""),
                      "image_seed": image_seed,
                      "image_denoise": image_denoise,
                      "updated_ts": time.time()})
            _save(d)
            return s
    rec = {"id": "sr_" + uuid.uuid4().hex[:10], "name": name,
           "character": str(character or "")[:2000],
           "ref_image": str(ref_image or ""),
           "image_seed": image_seed,
           "image_denoise": image_denoise,
           "created_ts": time.time(), "updated_ts": time.time()}
    d["series"].append(rec)
    _save(d)
    return rec


def delete(sid: str) -> bool:
    d = _load()
    n = len(d["series"])
    d["series"] = [s for s in d["series"] if s.get("id") != sid]
    if len(d["series"]) == n:
        return False
    _save(d)
    return True


def lock_prompt(series: dict[str, Any] | str | None) -> str:
    """Seri kaydı/adı → prompt'a eklenecek karakter kilidi metni.

    Boş dönerse hiçbir şey eklenmez. ``character`` zaten prompt
    parçası olarak saklanır (TR veya EN olabilir — model her iki
    dilde de anlar; EN önerilir)."""
    s = series if isinstance(series, dict) else resolve(str(series or ""))
    if not s:
        return ""
    ch = str(s.get("character") or "").strip()
    if not ch:
        return ""
    return ("CHARACTER LOCK — her karede ve her bölümde birebir aynı "
            "kalmalı, asla değiştirme: " + ch + ". ")


# Prompt başında "<ad> serisi" kalıbını yakalar — "ayşe serisi:
# sokakta yürüyor" → ("ayşe", "sokakta yürüyor").
_SERIES_PREFIX_RE = re.compile(
    r"^\s*([\wçğıöşüÇĞİÖŞÜ .\-]{2,60}?)\s+serisi?\s*[:：\-–]\s*", re.I)


def extract(prompt: str) -> tuple[str, str]:
    """Prompt'tan seri bağlamını ayıklar → (temiz_prompt, series_id).

    Kalıp: "<seri adı> serisi: <asıl prompt>". Eşleşen seri yoksa
    prompt aynen döner."""
    m = _SERIES_PREFIX_RE.match(prompt or "")
    if not m:
        return (prompt or "").strip(), ""
    name = m.group(1).strip()
    s = resolve(name)
    if not s:
        return (prompt or "").strip(), ""
    return (prompt[m.end():].strip() or prompt.strip(),
            str(s.get("id") or ""))
