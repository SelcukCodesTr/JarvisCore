"""Marjio profil sistemi — core | business | pro özellik gating'i.

Tek kod tabanı; profil seçimiyle satılabilir sürümler üretilir
(ROADMAP ürünleşme backlog'u). Seçim önceliği:

    --profile CLI arg > MARJIO_PROFILE env > data/profile.json > "pro"

Varsayılan "pro" — mevcut geliştirme kurulumunun davranışı değişmez;
installer/customer build `--profile=core` veya `business` geçer.

Üç katmanda uygulanır:
  1. HTTP API  — app.py middleware'i path prefix'e göre 403 döner
  2. Ajan araçları — _dispatch_intent/_tool_reply'de TOOL_TIERS kontrolü
  3. UI         — /api/profile yanıtına göre rail bölümleri gizlenir

Lisans koruması DEĞİLDİR — dürüst gating'dir; müşteri 5-10 olunca
telefon-evi lisans ayrıca değerlendirilir (ROADMAP notu).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
PROFILE_FILE = DATA / "profile.json"

PROFILES = ("core", "business", "pro")
_RANK = {p: i for i, p in enumerate(PROFILES)}
_DEFAULT = "pro"

# ---------------------------------------------------------------------------
# API path prefix → minimum profil. İlk eşleşen kural kazanır; listede
# olmayan /api/* yolları CORE sayılır (yeni endpoint ekleyen core
# varsayılanı açık bırakır — bilinçli seçim).
# ---------------------------------------------------------------------------

_API_RULES: tuple[tuple[str, str], ...] = (
    # --- pro-only: sosyal, botlar, karantina, admin ---
    ("/api/social", "pro"),
    ("/api/bots", "pro"),
    ("/api/bot/", "pro"),
    ("/api/quarantine", "pro"),
    ("/api/admin", "pro"),
    # --- business+: medya, araştırma, entegrasyon, MCP, skill, keşif ---
    ("/api/media", "business"),
    ("/api/research", "business"),
    ("/api/websearch", "business"),
    ("/api/webfetch", "business"),
    ("/api/linkcheck", "business"),
    ("/api/extllm", "business"),
    ("/api/vectormem", "business"),
    ("/api/knowledge", "business"),
    ("/api/subagents", "business"),
    ("/api/turkish", "business"),
    ("/api/integrations", "business"),
    ("/api/mcp", "business"),
    ("/api/skills", "business"),
    ("/api/skillpacks", "business"),
    ("/api/custom-tools", "business"),
    ("/api/capability/", "business"),
    ("/api/tools/candidates", "business"),
    ("/api/tools/discover", "business"),
    ("/api/connections", "business"),
    ("/api/whatsapp", "business"),
    # --- core: geri kalanı (chat, settings, files, projects, models,
    #     reminders, approvals, tasks, ui, status, agentruns, archive,
    #     tools/call, policy, version, onboarding, releases, suggestions)
)

# Ajan/araç katmanı: tool adı → minimum profil. Listede olmayan
# araçlar CORE'dur (dosya/komut/proje aracıları satılabilir temel).
_TOOL_TIERS: dict[str, str] = {
    # business — medya üretimi + internet erişimi + genişletilebilirlik
    "tts": "business", "stt": "business", "video": "business",
    "image": "business", "transcribe": "business",
    "fetch_url": "business", "browser_observe": "business",
    "web_search": "business", "linkcheck": "business",
    "custom": "business", "mcp_call": "business",
    "knowledge_ingest": "business", "knowledge_search": "business",
    # pro — sosyal yayın, sistem değişikliği, self-forging, karantina,
    # tarayıcı eylemi (dışa etki — her mutasyon onaylı)
    "social_post": "pro", "content_post": "pro",
    "system_install": "pro", "forge_tool": "pro",
    "quarantine_file": "pro", "browser_act": "pro",
}
# custom:<ad> öneki business sayılır (özel araçlar genişletilebilirlik)
_TOOL_PREFIX_TIERS = (("custom:", "business"),)

# UI rail bölümü → minimum profil (95-panels/rail data-sec eşleşmesi)
SECTION_TIERS: dict[str, str] = {
    "medya": "business",
    "yetenekler": "business",
    "botlar": "pro",
    "sosyal": "pro",
}

_cached: str | None = None


def _from_args() -> str | None:
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        if a == "--profile" and i + 1 < len(argv):
            return argv[i + 1].lower()
        if a.startswith("--profile="):
            return a.split("=", 1)[1].lower()
    return None


def current() -> str:
    """Aktif profil adını döner (core|business|pro)."""
    global _cached
    if _cached:
        return _cached
    p = (_from_args()
         or os.environ.get("MARJIO_PROFILE", "").lower()
         or "")
    if not p:
        try:
            p = str(json.loads(PROFILE_FILE.read_text(
                encoding="utf-8")).get("profile") or "").lower()
        except Exception:
            p = ""
    if p not in _RANK:
        p = _DEFAULT
    _cached = p
    return p


def rank(name: str | None = None) -> int:
    return _RANK[current() if name is None else name]


def api_min_tier(path: str) -> str:
    """API yolunun gerektirdiği minimum profil."""
    for prefix, tier in _API_RULES:
        if path.startswith(prefix):
            return tier
    return "core"


def api_allowed(path: str) -> bool:
    return rank() >= _RANK[api_min_tier(path)]


def tool_min_tier(tool: str) -> str:
    t = str(tool or "")
    if t in _TOOL_TIERS:
        return _TOOL_TIERS[t]
    for pre, tier in _TOOL_PREFIX_TIERS:
        if t.startswith(pre):
            return tier
    return "core"


def tool_allowed(tool: str) -> bool:
    return rank() >= _RANK[tool_min_tier(tool)]


def section_allowed(sec: str) -> bool:
    return rank() >= _RANK[SECTION_TIERS.get(sec, "core")]


def set_profile(name: str) -> dict[str, Any]:
    """data/profile.json'a yazar (nadir kullanım — genelde CLI/env)."""
    name = str(name or "").lower()
    if name not in _RANK:
        return {"ok": False, "error": f"Geçersiz profil: {name}",
                "profiles": list(PROFILES)}
    global _cached
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        PROFILE_FILE.write_text(json.dumps({"profile": name},
                                           ensure_ascii=False),
                                encoding="utf-8")
    except OSError as e:
        return {"ok": False, "error": str(e)}
    _cached = name
    return {"ok": True, "profile": name, "note":
            "Bir sonraki başlatmada geçerli olur (çalışan süreçte "
            "API/tool gating anında uygulanır)."}


def info() -> dict[str, Any]:
    cur = current()
    return {"profile": cur, "rank": _RANK[cur],
            "profiles": list(PROFILES),
            "tiers": {"api_rules": len(_API_RULES),
                      "tool_tiers": len(_TOOL_TIERS)},
            "sections_hidden": [s for s in SECTION_TIERS
                                if not section_allowed(s)]}
