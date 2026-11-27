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
        out = _smi(["--query-gpu=utilization.gpu,memory.used,memory.total,"
                    "temperature.gpu,power.draw",
                    "--format=csv,noheader,nounits"])
        if out is None:
            return None
        parts = [p.strip() for p in out.strip().split(",")]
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
        res["external_gpu"] = _gpu_compute_apps()
        return res
    except Exception:
        return None


# Kendi proseslerimiz — GPU'da görünmeleri normal, "dış yük" sayılmaz
_OWN_GPU_NAMES = ("llama-server", "llama.cpp", "python")

# VRAM eşiği — bunun altındaki yabancı prosesler (DWM, tarayıcı
# renderer'ı vb.) "dış yük" sayılmaz; oyun/ağır uygulama yakalanır.
_HEAVY_APP_MB = 500


def _smi(args: list[str]) -> str | None:
    try:
        out = subprocess.run(
            ["nvidia-smi"] + args, capture_output=True, text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return out.stdout if out.returncode == 0 else None
    except Exception:
        return None


def _gpu_compute_apps() -> list[dict[str, Any]]:
    """GPU belleği kullanan prosesler — kendi sunucularımız elenir.

    Oyun/başka uygulama GPU'dayken auto-pause'un gerçek hedefi budur;
    kendi llama-server'ımızın inference yükü 'dış yük' sayılmaz.
    """
    out = _smi(["--query-compute-apps=pid,process_name,used_memory",
                "--format=csv,noheader,nounits"])
    if not out:
        return []
    apps = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        name = parts[1].lower()
        if any(k in name for k in _OWN_GPU_NAMES):
            continue
        try:
            apps.append({"pid": int(parts[0]), "name": parts[1],
                         "mem_mb": int(float(parts[2].split()[0]))})
        except ValueError:
            apps.append({"pid": parts[0], "name": parts[1],
                         "mem_mb": 0})
    return apps


def update(threshold: int = DEFAULT_THRESHOLD) -> dict[str, Any]:
    """Tek örnek alır, durumu günceller, mevcut durumu döner."""
    s = sample()
    with _lock:
        if s is None:
            _state["error"] = "nvidia-smi yanıt vermedi"
        else:
            _state.update(s)
            # Dış yük: util eşiği VEYA >500MB VRAM kullanan yabancı
            # proses (oyun/render) — küçük sistem renderer'ları sayılmaz.
            heavy = any(a.get("mem_mb", 0) >= _HEAVY_APP_MB
                        for a in s.get("external_gpu", []))
            _state["busy"] = s["util"] >= threshold or heavy
            _state["heavy_external"] = heavy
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
