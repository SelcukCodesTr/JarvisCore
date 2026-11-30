"""Onay örüntüsü öğrenimi — PLAN-3.0 Faz 3.1.

Kullanıcının onayladığı (eylem tipi + hedef) kalıplarını sayar;
aynı kalıp yeterince onaylandıysa ve risk düşükse SERBEST modda
politika kapısı otomatik geçer. ÖĞRENMEYLE ASLA AÇILMAYANLAR:
silme, komut çalıştırma, sistem/dış eylemler, finans — güvenlik
için safe-set dışında her şey daima onay ister.

Kayıt: `data/approval_patterns.json`
  {"<tip>|<hedef>": {"a": onay_sayısı, "r": red_sayısı, "last": ts}}
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
FILE = DATA / "approval_patterns.json"

MIN_APPROVALS = 5        # otomatik geçiş için gereken onay sayısı
MAX_REJECTS = 0          # tek red bile güveni sıfırlar (muhafazakâr)
# Yalnızca bu eylem tipleri otomatik geçebilir — geri kalanı daima onaylı
_AUTO_TYPES = {"write_local"}
_lock = threading.RLock()

# Araç adı → politika eylem tipi (öğrenme tarafı için)
_TOOL_ACTION = {
    "write_file": "write_local", "edit_file": "write_local",
    "apply_patch": "write_local", "create_dir": "write_local",
    "append_file": "write_local",
    "artifact_create": "write_local", "artifact_update": "write_local",
}


def _norm_target(target: str) -> str:
    """Hedefi kalıp anahtarına indirger: dosya yolları için üst
    klasör, komutlar için ilk token."""
    t = (target or "").strip().lower()
    if not t:
        return ""
    if re.match(r"^[a-z]:[\\/]", t) or t.startswith(("/", "~/")):
        try:
            p = Path(t)
            # dosya uzantısı varsa üst klasör — kalıp "bu klasöre
            # yazma onaylı" anlamında
            if p.suffix:
                return str(p.parent).rstrip("\\/")
            return str(p).rstrip("\\/")
        except Exception:
            pass
    return t.split()[0][:60] if " " in t else t[:80]


def _key(action_type: str, target: str) -> str:
    return f"{action_type}|{_norm_target(target)}"


def _load() -> dict[str, Any]:
    if FILE.exists():
        try:
            return json.loads(FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save(d: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(FILE)


def record(action_type: str, target: str, *, approved: bool) -> None:
    """Onay/red kararını kalıp sayacına işler."""
    k = _key(action_type, target)
    if not k.endswith("|") and "|" in k:
        with _lock:
            d = _load()
            e = d.setdefault(k, {"a": 0, "r": 0, "last": 0})
            e["a" if approved else "r"] = int(e.get("a" if approved
                                               else "r") or 0) + 1
            e["last"] = time.time()
            # şişme: en zayıf 500 kalıp tutulur
            if len(d) > 500:
                for kk in sorted(d, key=lambda x: d[x].get("last") or 0
                                 )[:len(d) - 500]:
                    d.pop(kk, None)
            _save(d)
        # Karakter XP — onay küçük ödül, red form kaybettirir.
        try:
            from marjio.core import character as _ch  # noqa: PLC0415
            _ch.award("approval", 2 if approved else 0,
                      label=f"onay {'verildi' if approved else 'reddedildi'}",
                      form_delta=0 if approved else -4)
        except Exception:  # noqa: BLE001 — karakter opsiyonel
            pass


def record_tool(tool: str, target: str, *, approved: bool) -> None:
    """Araç adıyla kayıt — pending onay akışından çağrılır."""
    at = _TOOL_ACTION.get(str(tool or "").lower())
    if at:
        record(at, target or "", approved=approved)


def is_trusted(action_type: str, target: str,
               location_class: str | None = None) -> bool:
    """Kalıp otomatik geçişe güvenilir mi?"""
    if action_type not in _AUTO_TYPES:
        return False
    # Korunan/sistem konumları asla otomatik geçmez
    if location_class and location_class not in ("normal", ""):
        return False
    k = _key(action_type, target)
    e = _load().get(k) or {}
    return (int(e.get("a") or 0) >= MIN_APPROVALS
            and int(e.get("r") or 0) <= MAX_REJECTS)


# Oturum güveni (3.2) — süreç boyu bayrak; restart'ta sıfırlanır.
# Kullanıcı "/guven" ile açar/kapatır; açıkken write_local +
# normal konum onaysız geçer (silme/komut/sistem asla).
_SESSION_TRUST = False


def set_session_trust(on: bool) -> bool:
    global _SESSION_TRUST
    _SESSION_TRUST = bool(on)
    return _SESSION_TRUST


def session_trust() -> bool:
    return _SESSION_TRUST


def project_trust(path: str) -> str:
    """Yolun ait olduğu projenin trust seviyesi (3.3).

    'high' → write_local otomatik geçebilir. Proje kaydı yoksa
    ya da alan yoksa 'low' sayılır (muhafazakâr)."""
    lp = (path or "").lower().replace("/", "\\").rstrip("\\")
    if not lp:
        return "low"
    try:
        from .workspace import WorkspaceRegistry  # noqa: PLC0415
        from . import agentruns as _ar  # noqa: PLC0415
        reg = WorkspaceRegistry(_ar.DATA / "workspaces.json")
        best, best_len = "low", -1
        for p in reg.list_projects():
            root = str(p.get("root_path") or "").lower() \
                .replace("/", "\\").rstrip("\\")
            if root and (lp.startswith(root + "\\") or lp == root):
                if len(root) > best_len:
                    best_len = len(root)
                    best = str(p.get("trust") or "low")
        return best
    except Exception:
        return "low"


def stats() -> dict:
    d = _load()
    trusted = [k for k in d
               if int(d[k].get("a") or 0) >= MIN_APPROVALS
               and int(d[k].get("r") or 0) <= MAX_REJECTS]
    return {"patterns": len(d), "trusted": len(trusted),
            "session_trust": _SESSION_TRUST,
            "items": sorted(d.items(),
                            key=lambda kv: -(kv[1].get("a") or 0))[:20]}
