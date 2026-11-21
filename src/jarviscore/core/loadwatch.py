"""GPU yük izleyici — auto-pause için basit utilization örnekleyici.

nvidia-smi sorgusu ~50ms; scheduler tick'inde (30sn) çağrılır.
util ≥ eşik ise `is_busy()` True döner — ağır medya işleri (video
üretimi vb.) bu sırada reddedilir/ertelenir.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from typing import Any

DEFAULT_THRESHOLD = 85  # util %
HISTORY_MAX = 120       # ~1 saat @30sn
_state: dict[str, Any] = {"busy": False, "util": 0, "mem_used": 0,
                          "mem_total": 0, "ts": 0.0, "error": None}
_history: deque[dict[str, Any]] = deque(maxlen=HISTORY_MAX)
_lock = threading.Lock()


def sample() -> dict[str, Any] | None:
    """nvidia-smi'dan anlık util/VRAM/sıcaklık/güç okur."""
    try:
        out = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=utilization.gpu,memory.used,memory.total,"
             "temperature.gpu,power.draw",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if out.returncode != 0:
            return None
        parts = [p.strip() for p in out.stdout.strip().split(",")]
        if len(parts) < 3:
            return None
        res = {"util": int(parts[0]), "mem_used": int(parts[1]),
               "mem_total": int(parts[2])}
        if len(parts) >= 5:
            try:
                res["temp_c"] = int(float(parts[3]))
            except ValueError:
                pass
            try:
                res["power_w"] = float(parts[4])
            except ValueError:
                pass
        return res
    except Exception:
        return None


def update(threshold: int = DEFAULT_THRESHOLD) -> dict[str, Any]:
    """Tek örnek alır, durumu günceller, mevcut durumu döner."""
    s = sample()
    with _lock:
        if s is None:
            _state["error"] = "nvidia-smi yanıt vermedi"
        else:
            _state.update(s)
            _state["busy"] = s["util"] >= threshold
            _state["error"] = None
            _history.append({"ts": time.time(), **s})
        _state["ts"] = time.time()
        return dict(_state)


def is_busy() -> bool:
    with _lock:
        return bool(_state["busy"])


def status() -> dict[str, Any]:
    with _lock:
        return dict(_state)


def history(limit: int = 60) -> list[dict[str, Any]]:
    with _lock:
        return list(_history)[-limit:]
