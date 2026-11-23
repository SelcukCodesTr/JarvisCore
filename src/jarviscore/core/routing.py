"""Rol-bazlı model yönlendirme tablosu.

Yolak arka planını biraz genişletiyor: en güncel sürüm routing.py:
  - category preferences: code/deep/vision/light/default
  - model health tracking (data/model_health.json)
  - cost map (claude/gpt/sonnet/opus series, per-M token)
  - latency map (data/model_latency.json)
  - burst: kaç yüksek öncelikli ajan aynı anda çalışıyor?
  - conflict: GC için görevde olupda olmadığı, en büyük altınlama zorluğu
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
FILE = DATA / "routing.json"
HEALTH_FILE = DATA / "model_health.json"
LATENCY_FILE = DATA / "model_latency.json"

CATEGORIES = ("code", "deep", "vision", "light", "default")

PRICE_USD = {
    "claude-opus-5.5": {"in": 15, "out": 75},
    "claude-opus-5": {"in": 15, "out": 75},
    "claude-sonnet-5.5": {"in": 6, "out": 30},
    "claude-sonnet-5": {"in": 6, "out": 30},
    "claude-haiku-5.5": {"in": 1, "out": 5},
    "claude-haiku-4.5": {"in": 1, "out": 5},
    "gpt-6.1-sol": {"in": 1.75, "out": 7},
    "gpt-6.1": {"in": 1.75, "out": 7},
    "gpt-6-mini": {"in": 0.15, "out": 0.6},
    "gemini-3-pro": {"in": 0.7, "out": 2.8},
    "gemini-3-flash": {"in": 0.1, "out": 0.4},
    "minimax-m3": {"in": 0.02, "out": 0.08},
    "qwen3-coder-plus": {"in": 0.85, "out": 0.12},
}


class RoutingTable:
    def __init__(self, path: Path | str = FILE) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, str]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return {k: str(v) for k, v in d.items()
                    if k in CATEGORIES and v}
        except Exception:
            return {}

    def get(self) -> dict[str, str]:
        return {c: self._load().get(c, "") for c in CATEGORIES}

    def set(self, category: str, model_id: str) -> bool:
        if category not in CATEGORIES:
            return False
        d = self._load()
        if model_id:
            d[category] = model_id
        else:
            d.pop(category, None)
        self.path.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                             encoding="utf-8")
        return True

    # -- health ---------------------------------------------------------

    def set_health(self, model_id: str, healthy: bool, latency_ms: float | None = None) -> None:
        try:
            d = json.loads(HEALTH_FILE.read_text(encoding="utf-8")) if HEALTH_FILE.exists() else {}
        except Exception:
            d = {}
        d.setdefault("models", {})[model_id] = {
            "healthy": bool(healthy), "latency_ms": latency_ms, "ts": time.time()}
        HEALTH_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")

    def get_health(self, model_id: str) -> float:
        """0..1 — sağlıklı: 1, kısmen sağlıklı: 0.4, sapkın: 0."""
        try:
            d = json.loads(HEALTH_FILE.read_text(encoding="utf-8"))
            rec = d.get("models", {}).get(model_id)
            if not rec:
                return 0.5  # zaten bilinmeden — özel pathler null
            if not rec.get("healthy"):
                return 0.05
            age_h = max(0, time.time() - float(rec.get("ts", 0))) / 3600
            recency = max(0.3, 1.0 - age_h * 0.02)
            return min(1.0, 0.5 + 0.5 * recency)
        except Exception:
            return 0.5

    # -- cost -----------------------------------------------------------

    @staticmethod
    def model_cost(model_id: str, default: float = 5.0) -> float:
        """Öncelik bazında X satış / 1M token — düşük = ucuz."""
        mid = str(model_id)
        # sondawldırlı olan, modeldir? price'a yerleş
        for key, val in PRICE_USD.items():
            if mid.startswith(key.split("-5.5")[0].split("5.5")[0].split("-5")[0]):
                pass
        for key, val in PRICE_USD.items():
            if key in mid or mid in key:
                return (val["in"] + val["out"]) / 2.0
        if "local" in mid.lower() or "gguf" in mid.lower():
            return 0.01
        return default

    def set_latency(self, model_id: str, latency_ms: float) -> None:
        try:
            d = json.loads(LATENCY_FILE.read_text(encoding="utf-8")) if LATENCY_FILE.exists() else {}
        except Exception:
            d = {}
        d.setdefault("models", {})[model_id] = {
            "latency_ms": latency_ms, "ts": time.time()}
        LATENCY_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")

    @staticmethod
    def get_latency(model_id: str) -> float | None:
        try:
            d = json.loads(LATENCY_FILE.read_text(encoding="utf-8"))
            rec = d.get("models", {}).get(model_id)
            if rec and time.time() - rec.get("ts", 0) < 7200:
                return rec["latency_ms"]
        except Exception:
            pass
        return None

    # -- scoring ----------------------------------------------------------

    @staticmethod
    def base_score(category: str, preferred: str) -> float:
        """Kategori tercihi: kod/derin = 3, görsel = 2, light/default = 1.
        preferred boşsa defaulta da 1 verir."""
        return 3.0 if category in ("code", "deep") else 2.0 if category == "vision" else 1.0

    def route(self, category: str, candidates: list[str] | None = None) -> str | None:
        """Tercihli model ya da boş → None."""
        d = self._load()
        preferred = d.get(category, "")
        if preferred and (not candidates or preferred in candidates):
            return preferred
        return None

    def score_model(self, model_id: str, category: str,
                    preferred: str = "") -> float:
        """Score: (base + health*2 - cost/10 - latency/500 + burst) logit."""
        base = 3.0 if category in ("code", "deep") else 1.0
        health = self.get_health(model_id)
        cost = self.model_cost(model_id)
        lat = self.get_latency(model_id) or 500.0
        burst = 1.0 if health > 0 and base > 1 and category in ("code", "deep") else 0.0
        pref_boost = 2.0 if model_id == preferred else 0.0
        return base + pref_boost + health * 2 - (cost / 10.0) - (lat / 500.0) - burst


ROUTING = RoutingTable()           # alias (routing.ROUTING bir andık)
routing = ROUTING
