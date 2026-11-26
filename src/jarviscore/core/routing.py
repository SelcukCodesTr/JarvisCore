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
EVAL_RESULT_FILE = DATA / "routing_eval_results.json"
PROFILE_FILE = DATA / "routing_profiles.json"

CATEGORIES = ("code", "deep", "vision", "light", "default")

# BFCL araç adları → routing kategorileri. tools/eval_toolcall.py çıktısındaki
# ground-truth araç adlarından model×kategori başarı profili çıkarılır.
TOOL_CATEGORY_HINTS: dict[str, tuple[str, ...]] = {
    "code": ("write", "edit", "patch", "python", "git", "compile",
             "refactor", "test", "multi_edit", "apply_patch"),
    "deep": ("analy", "plan", "reason", "compare", "debug", "review",
             "summar", "explain", "solve"),
    "vision": ("image", "screenshot", "ocr", "visual", "camera", "video"),
    "light": ("search", "fetch", "weather", "time", "calc", "translate",
              "web", "read"),
}


def tool_category(tool_name: str) -> str:
    """BFCL araç adını bir routing kategorisine eşler."""
    low = str(tool_name or "").lower()
    for cat, hints in TOOL_CATEGORY_HINTS.items():
        if any(h in low for h in hints):
            return cat
    return "default"


def derive_profiles(records: list[dict[str, Any]] | dict[str, Any]) -> dict[str, Any]:
    """Eval sonuçlarından ``model → kategori → başarı oranı`` profili üretir.

    `tools/eval_toolcall.py --out` çıktısı tek kayıt veya kayıt listesi
    olabilir. Her kayıt ``model`` ve ``tool_stats`` anahtarlarını içerir.
    """
    if isinstance(records, dict):
        records = [records]
    profiles: dict[str, dict[str, list[int]]] = {}
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        model = str(rec.get("model") or "unknown")
        per = profiles.setdefault(model, {c: [0, 0] for c in CATEGORIES})
        stats = rec.get("tool_stats") or {}
        if not isinstance(stats, dict):
            continue
        for tool, st in stats.items():
            cat = tool_category(tool)
            try:
                ok, total = int(st.get("ok", 0)), int(st.get("total", 0))
            except (AttributeError, TypeError, ValueError):
                continue
            per[cat][0] += ok
            per[cat][1] += total
    return {
        model: {
            cat: round(ok / total, 4) if total else None
            for cat, (ok, total) in cats.items()
        }
        for model, cats in profiles.items()
    }


def load_profiles() -> dict[str, Any]:
    try:
        d = json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_profiles(profiles: dict[str, Any]) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    PROFILE_FILE.write_text(
        json.dumps(profiles, ensure_ascii=False, indent=1), encoding="utf-8")


def refresh_profiles(records=None) -> dict[str, Any]:
    """Eval sonuçlarını (veya kaydedilmiş çıktıyı) profillere çevirir."""
    if records is None:
        try:
            records = json.loads(EVAL_RESULT_FILE.read_text(encoding="utf-8"))
        except Exception:
            return load_profiles()
    profiles = derive_profiles(records)
    save_profiles(profiles)
    return profiles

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

    def health_known(self, model_id: str) -> bool:
        """Model için kayıtlı sağlık probu var mı?"""
        try:
            d = json.loads(HEALTH_FILE.read_text(encoding="utf-8"))
            return model_id in d.get("models", {})
        except Exception:
            return False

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
        """Yaklaşık 1M token başına USD maliyet — düşük = ucuz.

        PRICE_USD anahtarları model adı önekidir; en uzun eşleşen önek
        kazanır (ör. 'claude-opus-5.5' hem 'claude' hem kendi Anahtarı
        ile eşleşebilir). Yerel/GGUF modelleri ücretsiz kabul edilir.
        """
        mid = str(model_id)
        match: tuple[int, dict[str, float]] | None = None
        for key, val in PRICE_USD.items():
            if (key in mid or mid in key) and (match is None or len(key) > match[0]):
                match = (len(key), val)
        if match is not None:
            return (match[1]["in"] + match[1]["out"]) / 2.0
        low = mid.lower()
        if "local" in low or "gguf" in low or "lm_studio" in low:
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
    def base_score(category: str, is_preferred: bool = False) -> float:
        """Kategori taban puanı: kod/derin = 3, görsel = 2, diğer = 1.

        `is_preferred` bu modelin kategori için açıkça tercih edildiğini
        belirtir; tercih bonusu (+2) tek yerde uygulanır.
        """
        base = (3.0 if category in ("code", "deep")
                else 2.0 if category == "vision" else 1.0)
        return base + (2.0 if is_preferred else 0.0)

    @staticmethod
    def profile_score(model_id: str, category: str) -> float:
        """BFCL profilinden gelen 0..1 başarı oranı (veri yoksa 0)."""
        prof = (load_profiles().get(str(model_id)) or {})
        val = prof.get(category)
        try:
            return float(val or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def route(self, category: str, candidates: list[str] | None = None) -> str | None:
        """Önce sabitlenen tercih, yoksa adayları skora göre sırala."""
        d = self._load()
        preferred = d.get(category, "")
        pool = list(candidates) if candidates else []
        if preferred and (not pool or preferred in pool):
            return preferred
        if not pool:
            return None
        return max(pool, key=lambda m: self.score_model(m, category, preferred))

    def score_model(self, model_id: str, category: str,
                    preferred: str = "", burst: float = 0.0) -> float:
        """Score = taban + tercih + sağlık*2 + burst + profil*2
                  − maliyet/10 − gecikme/500.

        `burst` aynı anda çalışan yüksek öncelikli ajan sayısı gibi bir
        eşzamanlılık göstergesidir; pozitif yönde skoru artırır (doküman
        sözleşmesi). `profil`, BFCL eval sonuçlarından türetilen kategori
        başarı oranıdır; veri yoksa 0. Öntanımlılar mevcut çağrıcıları
        değiştirmez.
        """
        health = self.get_health(model_id)
        cost = self.model_cost(model_id)
        lat = self.get_latency(model_id) or 500.0
        return (self.base_score(category, model_id == preferred)
                + health * 2.0 + float(burst)
                + self.profile_score(model_id, category) * 2.0
                - cost / 10.0 - lat / 500.0)


ROUTING = RoutingTable()           # alias (routing.ROUTING bir andık)
routing = ROUTING
