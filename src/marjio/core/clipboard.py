"""Akıllı pano dinleyicisi — arka planda pano geçmişi tutar.

tkinter clipboard_get ile ~1.5sn'de bir yoklar (harici süreç yok).
Yalnızca metin; max 4KB/kayıt, son 100 kayıt bellekte + JSON'da.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

MAX_ITEMS = 100
MAX_LEN = 4096
POLL_SEC = 1.5

DATA_PATH = Path(__file__).resolve().parents[3] / "data" / "clipboard_history.json"

_state: dict[str, Any] = {"items": [], "last_hash": None, "running": False}
_lock = threading.Lock()
_tk_root = None


def _root():
    """Gizli Tk kökü — clipboard erişimi için."""
    global _tk_root
    if _tk_root is None:
        import tkinter as tk
        _tk_root = tk.Tk()
        _tk_root.withdraw()
        _tk_root.clipboard_clear()  # bizim boş Clipboard sahipliğimiz olmasın
    return _tk_root


def _load() -> None:
    try:
        data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        _state["items"] = data.get("items", [])[-MAX_ITEMS:]
    except Exception:
        _state["items"] = []


def _save() -> None:
    try:
        DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = DATA_PATH.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"items": _state["items"]}, ensure_ascii=False,
                       indent=1), encoding="utf-8")
        tmp.replace(DATA_PATH)
    except Exception:
        pass


def _poll_once() -> str | None:
    """Panoyu okur; yeni içerik varsa kaydeder, içeriği döner."""
    try:
        text = _root().clipboard_get()
    except Exception:
        return None
    if not isinstance(text, str):
        return None
    text = text.strip("\x00").strip()
    if not text or len(text) > MAX_LEN:
        return None
    h = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
    with _lock:
        if h == _state["last_hash"]:
            return None
        _state["last_hash"] = h
        _state["items"].append({
            "ts": time.time(), "text": text[:MAX_LEN],
            "len": len(text),
        })
        del _state["items"][:-MAX_ITEMS]
        _save()
    return text


def watch_loop() -> None:
    """Sürekli dinleme — daemon thread'de çalışır."""
    _load()
    _state["running"] = True
    try:
        while _state["running"]:
            try:
                _poll_once()
            except Exception:
                pass
            time.sleep(POLL_SEC)
    finally:
        _state["running"] = False


def start() -> None:
    if _state["running"]:
        return
    t = threading.Thread(target=watch_loop, daemon=True,
                         name="clipboard-watch")
    t.start()


def history(limit: int = 20) -> list[dict[str, Any]]:
    with _lock:
        return list(reversed(_state["items"][-limit:]))


def clear() -> int:
    with _lock:
        n = len(_state["items"])
        _state["items"] = []
        _state["last_hash"] = None
        _save()
        return n


def status() -> dict[str, Any]:
    with _lock:
        return {"running": _state["running"],
                "count": len(_state["items"])}
