"""Canlı telemetri — RAM/VRAM/GPU sıcaklığı/token hızı tek noktada.

Kaynaklar:
  - RAM: GlobalMemoryStatusEx (ctypes)
  - GPU: nvidia-smi (sıcaklık, kullanım, VRAM)
  - token/s: llama-server /metrics prometheus sayaçları — iki yoklama
    arasındaki fark / geçen süre (modül-içi son örnek)

Saf okuma — hiçbir şeye yazmaz, süreç başlatmaz.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
import urllib.request
from typing import Any

_last_metrics: dict[str, float] = {"ts": 0.0, "prompt": 0.0,
                                   "predicted": 0.0}


def _ram() -> dict[str, Any]:
    try:
        import ctypes

        class M(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        s = M()
        s.dwLength = ctypes.sizeof(M)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
        total = s.ullTotalPhys / (1024 ** 3)
        free = s.ullAvailPhys / (1024 ** 3)
        return {"total_gb": round(total, 1), "free_gb": round(free, 1),
                "used_pct": round(100 * (1 - free / total), 1) if total else 0}
    except Exception:
        return {}


def _gpu() -> dict[str, Any]:
    try:
        out = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=memory.used,memory.total,utilization.gpu,"
             "temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if out.returncode == 0 and out.stdout.strip():
            used, total, util, temp = [
                float(x.strip()) for x in
                out.stdout.strip().splitlines()[0].split(",")[:4]]
            return {"vram_used_mb": int(used), "vram_total_mb": int(total),
                    "vram_used_pct": round(100 * used / total, 1)
                    if total else 0,
                    "gpu_util_pct": round(util, 1),
                    "gpu_temp_c": int(temp)}
    except Exception:
        pass
    return {}


_COUNTER_RE = {
    "prompt": re.compile(r"prompt_tokens_total\s+(\d+)"),
    "predicted": re.compile(r"(?:predicted|generation)_tokens_total"
                            r"\s+(\d+)"),
}


def _llm_counters(base_url: str) -> dict[str, float] | None:
    """llama-server /metrics'ten token sayaçlarını çek."""
    try:
        with urllib.request.urlopen(f"{base_url}/metrics",
                                    timeout=3) as r:
            text = r.read().decode("utf-8", "replace")
        out = {}
        for key, rx in _COUNTER_RE.items():
            m = rx.search(text)
            if m:
                out[key] = float(m.group(1))
        return out or None
    except Exception:
        return None


def snapshot(llm_base_url: str | None = None,
             llm_status: dict | None = None) -> dict[str, Any]:
    """Tek telemetry anlık görüntüsü."""
    global _last_metrics
    out: dict[str, Any] = {"ts": time.time(),
                          "ram": _ram(), "gpu": _gpu()}

    if llm_status:
        out["llm"] = {"reachable": llm_status.get("reachable"),
                      "loaded_model": llm_status.get("loaded_model"),
                      "managed": llm_status.get("managed")}

    if llm_base_url:
        cur = _llm_counters(llm_base_url)
        now = time.time()
        if cur:
            dt = now - _last_metrics["ts"]
            rates = {}
            for k in ("prompt", "predicted"):
                if k in cur and k in _last_metrics:
                    d = cur[k] - _last_metrics[k]
                    rates[k + "_per_s"] = round(d / dt, 1) if dt > 0.5 else 0
            _last_metrics.update(cur)
            _last_metrics["ts"] = now
            out["tokens"] = {"prompt_total": cur.get("prompt"),
                             "predicted_total": cur.get("predicted"),
                             "prompt_tps": rates.get("prompt_per_s"),
                             "gen_tps": rates.get("predicted_per_s")}
        else:
            out["tokens"] = None
    return out
