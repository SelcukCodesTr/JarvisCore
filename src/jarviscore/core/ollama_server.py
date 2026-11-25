"""Ollama koprusu — Faz C3.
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

from .model_inventory import ModelInventory  # noqa: F401


class OllamaServer:
    """Ollama çalışma zamanı köprüsü.

    docs/06: JarvisCore model çalıştırmayı kendi içinde sunar; kullanıcı
    ayrı pencere açmaz. Ollama bu makinede kurulu olduğundan mevcut GGUF
    çekirdeklerini doğrudan kullanırız. `ollama serve` gerekirse arka
    planda başlatılır.
    """

    def __init__(self, exe: str | None = None, host: str = "127.0.0.1",
                 port: int = 11434) -> None:
        self.exe = exe or self._find_exe()
        self.host = host
        self.port = port
        self._proc: subprocess.Popen | None = None

    @staticmethod
    def _find_exe() -> str | None:
        found = shutil.which("ollama")
        if found:
            return found
        candidate = (Path.home() / "AppData" / "Local" / "Programs"
                     / "Ollama" / "ollama.exe")
        return str(candidate) if candidate.exists() else None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    # -- HTTP yardımcıları ----------------------------------------------------

    def _get(self, path: str, timeout: float = 3.0):
        try:
            with urllib.request.urlopen(self.base_url + path,
                                        timeout=timeout) as r:
                return json.loads(r.read().decode())
        except Exception:
            return None

    def _post(self, path: str, payload: dict, timeout: float = 600.0):
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            self.base_url + path, data=data,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            return {"error": str(e)}

    # -- durum -----------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        # Kapalı porta connect timeout'a düşüyor (RST yok) — status
        # ısıtılmış yolda; 1sn yeterli, 3sn timeout'u gereksizdi.
        tags = self._get("/api/tags", timeout=1.0)
        # Sunucu kapalıysa /api/ps'yi de sorma — ikinci timeout'u atla.
        ps = self._get("/api/ps", timeout=1.0) if tags is not None else None
        return {
            "installed": bool(self.exe),
            "reachable": tags is not None,
            "running_managed": (self._proc is not None
                                and self._proc.poll() is None),
            "models": [m.get("name") for m in (tags or {}).get("models", [])],
            "loaded": [m.get("name") for m in (ps or {}).get("models", [])],
        }

    def ensure_running(self, wait: float = 15.0) -> dict[str, Any]:
        """Sunucu kapalıysa `ollama serve` arka planda başlatır."""
        if self.status()["reachable"]:
            return {"ok": True, "already": True}
        if not self.exe:
            return {"ok": False, "error": "ollama.exe bulunamadı."}
        try:
            si = None
            _si_cls = getattr(subprocess, "STARTUPINFO", None)
            if _si_cls is not None:
                si = _si_cls()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = 0  # SW_HIDE
            self._proc = subprocess.Popen(
                [self.exe, "serve"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                startupinfo=si)
        except OSError as e:
            return {"ok": False, "error": f"ollama serve başlatılamadı: {e}"}
        import time as _t
        deadline = _t.time() + wait
        while _t.time() < deadline:
            if self.status()["reachable"]:
                return {"ok": True, "already": False}
            _t.sleep(0.5)
        return {"ok": False, "error": "ollama serve zamanında açılmadı."}

    # -- envanter ---------------------------------------------------------------

    def list_models(self) -> list[dict[str, Any]]:
        tags = self._get("/api/tags") or {}
        return tags.get("models", [])

    def sync_inventory(self, inventory: "ModelInventory") -> list[dict[str, Any]]:
        """Ollama'daki modelleri envantere 'öneri' olarak işler.

        docs/06: sistem modeli tek taraflı eklemez; buradaki kayıtlar
        source='ollama-scan' ile gelir ve etkinleştirme onay ister.
        Yalnızca henüz envanterde runtime_ref'i olmayanları ekler.
        """
        existing = {r.runtime_ref for r in inventory.all()}
        added = []
        for m in self.list_models():
            ref = f"ollama://{m.get('name')}"
            if ref in existing:
                continue
            name = (m.get("name") or "").split(":")[0]
            rec = inventory.add(
                name=name or m.get("name"), path=ref,
                size_bytes=int(m.get("size", 0)),
                license=(m.get("details") or {}).get("license") or "unknown",
                source="ollama-scan", backend="ollama", runtime_ref=ref,
                notes=f"Ollama modeli: {m.get('name')} · "
                      f"{(m.get('details') or {}).get('family', '?')} · "
                      f"{(m.get('details') or {}).get('parameter_size', '?')}",
            )
            added.append(rec.to_dict())
        return added

    # -- çıkarım ------------------------------------------------------------------

    def chat(self, model: str, messages: list[dict[str, str]], *,
             temperature: float = 0.7, max_tokens: int = 1024,
             timeout: float = 900.0) -> dict[str, Any]:
        """Ollama-native /api/chat — OpenAI uyumluluğu için /v1 de var ama
        native uç 'think' ve num_ctx gibi opsiyonları daha iyi taşır."""
        return self._post("/api/chat", {
            "model": model, "messages": messages, "stream": False,
            "options": {"temperature": temperature,
                        "num_predict": max_tokens},
        }, timeout=timeout)

    def warmup(self, model: str) -> dict[str, Any]:
        """Modeli belleğe al (yükleme uzun sürebilir)."""
        return self._post("/api/generate", {
            "model": model, "prompt": "", "stream": False,
            "keep_alive": "10m",
        }, timeout=900.0)

    def unload(self, model: str) -> dict[str, Any]:
        return self._post("/api/generate", {
            "model": model, "prompt": "", "stream": False,
            "keep_alive": 0,
        }, timeout=60.0)
