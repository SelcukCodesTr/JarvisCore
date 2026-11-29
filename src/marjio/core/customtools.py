"""Özel araç kayıt defteri — kullanıcı onaylı komut şablonları.

Her kayıt: {id, name, description, command, enabled}.
`command` çalıştırılabilir bir komut şablonudur; {args}/{query} yerine
kullanıcı argümanı konur. Çalıştırma her zaman ToolLayer.run_command
üzerinden geçer → PolicyEngine onay akışı korunur. Kayıtlar
quarantine onayından sonra burada yaşar.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
STORE = DATA / "custom_tools.json"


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


def list_tools() -> list[dict[str, Any]]:
    return _load()


def add(name: str, command: str, *, description: str = "",
        enabled: bool = True, expect: str = "") -> dict[str, Any]:
    name = (name or "").strip()
    command = (command or "").strip()
    if not name or not command:
        return {"ok": False, "error": "name ve command gerekli"}
    items = _load()
    if any(t["name"] == name for t in items):
        return {"ok": False, "error": f"'{name}' zaten kayıtlı"}
    rec = {"id": uuid.uuid4().hex[:10], "name": name,
           "description": description, "command": command,
           "enabled": enabled, "created_at": time.time(),
           "expect": (expect or "").strip()[:300]}
    items.append(rec)
    _save(items)
    return {"ok": True, "tool": rec}


def remove(tool_id: str) -> bool:
    items = _load()
    new = [t for t in items if t["id"] != tool_id]
    if len(new) == len(items):
        return False
    _save(new)
    return True


def set_enabled(tool_id: str, enabled: bool) -> dict | None:
    items = _load()
    for t in items:
        if t["id"] == tool_id:
            t["enabled"] = bool(enabled)
            _save(items)
            return t
    return None


def set_expect(tool_id: str, expect: str) -> dict | None:
    """Test beklentisi — çıktı bu regex'e uymalı (boş = beklenti yok)."""
    items = _load()
    for t in items:
        if t["id"] == tool_id:
            t["expect"] = (expect or "").strip()[:300]
            _save(items)
            return t
    return None


def get(tool_id: str) -> dict | None:
    return next((t for t in _load() if t["id"] == tool_id), None)


def find(name_or_id: str, *, enabled_only: bool = True) -> dict | None:
    """İsim veya id ile araç bulur. İsim eşleşmesi katı değildir:
    boşluk/_/- farkı ve büyük/küçük harf yok sayılır."""
    key = (name_or_id or "").strip().lower()
    if not key:
        return None
    norm = key.replace(" ", "-").replace("_", "-")
    for t in _load():
        if enabled_only and not t.get("enabled", True):
            continue
        tn = (t.get("name") or "").lower().replace(" ", "-").replace("_", "-")
        if t["id"] == key or tn == norm or tn == key:
            return t
    return None


def render(command: str, args: str = "") -> str:
    """Şablona argümanları yerleştirir: {args} → args, {query} → args."""
    return (command.replace("{args}", args).replace("{query}", args)
            .strip())
