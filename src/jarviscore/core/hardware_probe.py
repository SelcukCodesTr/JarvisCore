"""Donanim sorgulama (VRAM/RAM/CPU) — Faz C3.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


class HardwareProbe:
    """Çalıştırma donanımı envanteri — model kararı kullanıcıya aittir."""

    @staticmethod
    def report() -> dict[str, Any]:
        ram_gb = 0.0
        try:
            import ctypes
            class MEMSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            s = MEMSTATUSEX()
            s.dwLength = ctypes.sizeof(MEMSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
            ram_gb = round(s.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            pass

        gpu = {"name": None, "vram_gb": None, "cuda": False}
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if out.returncode == 0 and out.stdout.strip():
                name, mem = out.stdout.strip().splitlines()[0].split(",")[:2]
                gpu = {"name": name.strip(), "vram_gb": round(int(mem.strip()) / 1024, 1),
                       "cuda": True}
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

        return {
            "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
            "cpu": platform.processor() or platform.machine(),
            "ram_gb": ram_gb,
            "gpu": gpu,
            "python": platform.python_version(),
        }
