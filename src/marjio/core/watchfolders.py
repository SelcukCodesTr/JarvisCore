"""Sıcak klasörler — izlenen dizinlerdeki yeni dosyaları yakalar.

Kayıtlar data/watch_folders.json'da saklanır. `scan()` her çağrıda
(kural olarak 30 sn'lik scheduler tick'i) izlenen köklerde yinelemeli
dosya taraması yapar; `last_seen`'den yeni dosyaları döndürür.
Baseline: kayıt anında mevcut dosyalar "görüldü" sayılır — yalnızca
sonradan oluşan/değişen dosyalar bildirilir.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
STORE = DATA / "watch_folders.json"
MAX_FILES_PER_SCAN = 5000
_LOCK = threading.RLock()


def _load() -> list[dict[str, Any]]:
    if STORE.exists():
        try:
            d = json.loads(STORE.read_text(encoding="utf-8"))
            return d if isinstance(d, list) else []
        except Exception:
            pass
    return []


def _save(items: list[dict[str, Any]]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    # Atomik yazım — scheduler thread'i ile API thread'i aynı anda
    # yazarsa dosya yarıda kalmasın (proje standardı: tmp+replace).
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(STORE)


def _snapshot(root: Path, pattern: str) -> dict[str, float]:
    """{göreli_yol: mtime} — tarama üst sınırı MAX_FILES_PER_SCAN."""
    out: dict[str, float] = {}
    try:
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                if len(out) >= MAX_FILES_PER_SCAN:
                    return out
                p = Path(dirpath) / fn
                try:
                    rel = str(p.relative_to(root))
                    if pattern and pattern != "*":
                        import fnmatch
                        if not fnmatch.fnmatch(fn, pattern):
                            continue
                    out[rel] = p.stat().st_mtime
                except OSError:
                    continue
    except OSError:
        pass
    return out


def add(path: str, *, pattern: str = "*",
        recursive: bool = True) -> dict[str, Any]:
    root = Path(path)
    if not root.is_dir():
        return {"ok": False, "error": f"Klasör yok: {path}"}
    with _LOCK:
        items = _load()
        rec = {"id": uuid.uuid4().hex[:10], "path": str(root.resolve()),
               "pattern": pattern or "*", "recursive": bool(recursive),
               "enabled": True, "created": time.time(),
               "last_scan": time.time(),
               "seen": _snapshot(root, pattern or "*")
               if recursive else {}}
        items.append(rec)
        _save(items)
        return {"ok": True, "watch": rec}


def list_watches() -> list[dict[str, Any]]:
    return _load()


def remove(wid: str) -> bool:
    with _LOCK:
        items = _load()
        new = [w for w in items if w.get("id") != wid]
        if len(new) == len(items):
            return False
        _save(new)
        return True


def set_enabled(wid: str, enabled: bool) -> bool:
    with _LOCK:
        items = _load()
        for w in items:
            if w.get("id") == wid:
                w["enabled"] = bool(enabled)
                _save(items)
                return True
        return False


def scan() -> list[dict[str, Any]]:
    """Tüm aktif izlemelerde yeni/değişen dosyaları döndürür.

    Dönen öğeler: {watch_id, path, files:[{path,mtime,size}], count}
    """
    events = []
    with _LOCK:
        items = _load()
        changed = False
        for w in items:
            if not w.get("enabled", True):
                continue
            root = Path(w.get("path") or "")
            if not str(root) or root == Path(".") or not root.is_dir():
                continue
            now = _snapshot(root, w.get("pattern") or "*") \
                if w.get("recursive", True) else {}
            seen = w.get("seen") or {}
            new_files = []
            for rel, mt in now.items():
                if rel not in seen or seen[rel] != mt:
                    fp = root / rel
                    try:
                        new_files.append({"path": str(fp), "mtime": mt,
                                          "size": fp.stat().st_size})
                    except OSError:
                        pass
            w["seen"] = now
            w["last_scan"] = time.time()
            changed = True
            if new_files:
                events.append({"watch_id": w["id"], "path": str(root),
                               "files": new_files[:50],
                               "count": len(new_files)})
        if changed:
            _save(items)
    return events
