"""Skill-from-success: başarılı araç zincirlerini yetenek adayına çevirir.

Her başarılı sohbet turunda `observe(message, tools)` çağrılır. Aynı
araç dizisi (sıra dahil) 2+ kez başarıyla tekrarlanırsa kayıt
"candidate" olur. Kullanıcı onaylarsa `approved` skill olur —
tekrar kullanım `invoke()` ile orijinal mesaj + araç ipucu olarak
döner (model planlamayı atlar, araçları doğrudan çalıştırır).

Kayıtlar: data/skill_candidates.json — kullanıcı verisi, silinmez.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
STORE = DATA / "skill_candidates.json"
MIN_HITS = 2


def _load() -> list[dict[str, Any]]:
    if STORE.exists():
        try:
            return json.loads(STORE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []


def _save(items: list[dict[str, Any]]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(items, ensure_ascii=False, indent=2),
                     encoding="utf-8")


def _key(tools: list[str]) -> str:
    return "|".join(t for t in tools if t)


def observe(message: str, tools: list[str]) -> dict | None:
    """Başarılı tur kaydı. Tekrar eden desen ≥MIN_HITS ise aday olur."""
    tools = [t for t in (tools or []) if t]
    if not tools:
        return None
    items = _load()
    k = _key(tools)
    rec = next((r for r in items if r["key"] == k), None)
    if rec is not None and rec.get("status") == "rejected":
        # Kullanıcı bu deseni reddetti — aynı key için yeni
        # 'watching' kaydı açma; sonsuz red→aday döngüsü kapanır.
        # Geri almak için kayıt silinip desen yeniden gözlenir.
        return None
    if rec is None:
        rec = {"id": uuid.uuid4().hex[:10], "key": k, "tools": tools,
               "hits": 0, "status": "watching",
               "example_message": (message or "")[:300],
               "created_at": time.time(), "last_seen": time.time()}
        items.append(rec)
    rec["hits"] += 1
    rec["last_seen"] = time.time()
    # example_message İLK gözlemde sabitlenir — sonraki turlarda
    # üzerine yazılmaz; invoke edilen istek kararlı kalır.
    if rec["hits"] >= MIN_HITS and rec["status"] == "watching":
        rec["status"] = "candidate"
        rec["candidate_at"] = time.time()
    _save(items)
    return rec if rec["status"] == "candidate" else None


def list_skills(status: str | None = None) -> list[dict[str, Any]]:
    items = _load()
    if status:
        items = [r for r in items if r.get("status") == status]
    return sorted(items, key=lambda r: -r.get("hits", 0))


def set_status(skill_id: str, status: str) -> dict | None:
    """approved | rejected | watching geçişi."""
    if status not in ("approved", "rejected", "watching"):
        return None
    items = _load()
    for r in items:
        if r["id"] == skill_id:
            r["status"] = status
            _save(items)
            return r
    return None


def get(skill_id: str) -> dict | None:
    return next((r for r in _load() if r["id"] == skill_id), None)


def remove(skill_id: str) -> bool:
    """Skill kaydını kalıcı siler."""
    items = _load()
    kept = [r for r in items if r.get("id") != skill_id]
    if len(kept) == len(items):
        return False
    _save(kept)
    return True


def invoke(skill_id: str) -> dict | None:
    """Onaylı skill'i çalıştırılabilir hale getirir.

    Dönen dict: {"message": orijinal istek, "tools": beklenen zincir,
    "hint": modele verilecek tekrar talimatı}. Çağıran taraf bunu
    chat akışına sokar — araçlar politika kapısından yine geçer.
    """
    r = get(skill_id)
    if not r or r.get("status") != "approved":
        return None
    tools = r.get("tools") or []
    return {
        "id": r["id"],
        "message": r.get("example_message", ""),
        "tools": tools,
        "hint": ("Bu görev daha önce başarılı oldu. Araç zinciri: "
                 + " → ".join(tools)
                 + ". Aynı sırayla çalıştır, gereksiz keşiften kaçın."),
        "hits": r.get("hits", 0),
    }
