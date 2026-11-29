"""Yetenek içgörüleri — kullanım sıklığı, sağlık, kullanılmayanlar,
örtüşme. Tek journal taramasından (son 90g) türetilir, 60sn önbellekli.

Journal şekilleri (üretim noktaları):
- custom tool: kind="tool", data.tool_id, summary "Özel araç çağrıldı:"
- MCP çağrı : kind="tool", data.server (+ tool, ok)
- skill invoke: kind="skills", data.skill_id (panel "▶ çalıştır")
- custom-tool ret: kind="policy_decision", data.tool=="custom_tool",
  data.target=rendered komut, data.decision.allowed==False
"""

from __future__ import annotations

import re
import time
from typing import Any

_CACHE: dict[str, Any] = {"t": 0.0, "data": None}
_TTL = 60.0

_CMD_NORM = re.compile(r"\s+")


def _norm_cmd(cmd: str) -> str:
    """Örtüşme karşılaştırması için komut normalizasyonu —
    {args}/{query} ve fazladan boşluklar atılır."""
    s = (cmd or "").lower()
    s = s.replace("{args}", " ").replace("{query}", " ")
    return _CMD_NORM.sub(" ", s).strip(" .")


def compute(journal, custom_tools: list[dict],
            skills: list[dict], mcp_servers: list[dict],
            *, now: float | None = None) -> dict[str, Any]:
    """journal: Journal örneği; diğerleri ilgili store listeleri.
    90 günlük pencerede tek tarama; sonuçlar 60sn cache'lenir."""
    now = now or time.time()
    c = _CACHE
    if c["data"] is not None and now - c["t"] < _TTL:
        return c["data"]

    t30 = now - 30 * 86400
    t90 = now - 90 * 86400
    t7 = now - 7 * 86400
    # 90g sayaçlar (kullanılmayan tespiti) + 30g sayaçlar (sıklık)
    u90 = {"custom": {}, "mcp": {}, "skills": {}}
    u30 = {"custom": {}, "mcp": {}, "skills": {}}
    daily: dict[str, int] = {}   # 7g araç çağrısı — gün bazlı
    denials: dict[str, int] = {}
    tool_calls = 0
    try:
        entries = journal.tail(20000, since=t90)
    except TypeError:  # eski imza — since'siz fallback
        entries = journal.tail(20000)
    for e in entries:
        try:
            ts = float(e.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if ts < t90:
            continue
        kind = e.get("kind")
        data = e.get("data") or {}
        bucket = u30 if ts >= t30 else None
        if kind == "tool":
            if ts >= t30:
                tool_calls += 1
            if ts >= t7:
                day = time.strftime("%Y-%m-%d", time.localtime(ts))
                daily[day] = daily.get(day, 0) + 1
            tid = data.get("tool_id")
            sid = data.get("server")
            if tid:
                u90["custom"][tid] = u90["custom"].get(tid, 0) + 1
                if bucket is not None:
                    u30["custom"][tid] = u30["custom"].get(tid, 0) + 1
            if sid:
                u90["mcp"][sid] = u90["mcp"].get(sid, 0) + 1
                if bucket is not None:
                    u30["mcp"][sid] = u30["mcp"].get(sid, 0) + 1
        elif kind == "skills":
            # yalnızca gerçek invoke sayılır — durum değişimi
            # ("Skill onaylandı") ve paketleme çağrıları sayılmaz
            if "çağrıldı" not in str(e.get("summary") or ""):
                continue
            sk = data.get("skill_id")
            if sk:
                u90["skills"][sk] = u90["skills"].get(sk, 0) + 1
                if bucket is not None:
                    u30["skills"][sk] = u30["skills"].get(sk, 0) + 1
        elif kind == "policy_decision" and bucket is not None:
            if data.get("tool") == "custom_tool":
                dec = data.get("decision") or {}
                if dec.get("allowed") is False:
                    tgt = str(data.get("target") or "?")[:80]
                    denials[tgt] = denials.get(tgt, 0) + 1

    # ---- kullanılmayanlar (90g hiç çağrı yok) ----
    unused = {
        "custom": [t["id"] for t in custom_tools
                   if t.get("enabled", True)
                   and u90["custom"].get(t["id"], 0) == 0],
        "mcp": [s["id"] for s in mcp_servers
                if s.get("enabled", True)
                and u90["mcp"].get(s["id"], 0) == 0],
        "skills": [s["id"] for s in skills
                   if s.get("status") == "approved"
                   and u90["skills"].get(s["id"], 0) == 0],
    }

    # ---- örtüşme: aynı normalize komutlu custom tool çiftleri ----
    by_cmd: dict[str, list[str]] = {}
    for t in custom_tools:
        n = _norm_cmd(t.get("command") or "")
        if n:
            by_cmd.setdefault(n, []).append(t.get("name") or t["id"])
    dups = [names for names in by_cmd.values() if len(names) > 1]

    # ---- sağlık skoru ----
    issues: list[dict[str, Any]] = []
    total_items = 0
    for t in custom_tools:
        if not t.get("enabled", True):
            continue
        total_items += 1
        # ret sayısını komut prefix'iyle eşle
        pref = _norm_cmd(t.get("command") or "").split(" ")[0]
        n_den = sum(c for tgt, c in denials.items()
                    if _norm_cmd(tgt).startswith(pref)) if pref else 0
        if n_den >= 3:
            issues.append({"kind": "custom", "id": t["id"],
                           "label": t.get("name") or t["id"],
                           "level": "warn",
                           "detail": f"{n_den} politika reddi (30g)"})
        elif u90["custom"].get(t["id"], 0) == 0:
            issues.append({"kind": "custom", "id": t["id"],
                           "label": t.get("name") or t["id"],
                           "level": "info", "detail": "90g'de hiç çağrılmadı"})
    for s in mcp_servers:
        if not s.get("enabled", True):
            continue
        total_items += 1
        fc = int(s.get("fail_count") or 0)
        probe = s.get("probe") or {}
        if fc >= 3 or (probe and probe.get("ok") is False):
            issues.append({"kind": "mcp", "id": s["id"],
                           "label": s.get("name") or s["id"],
                           "level": "bad",
                           "detail": f"bağlantı sorunu (fail×{fc})"})
        elif u90["mcp"].get(s["id"], 0) == 0:
            issues.append({"kind": "mcp", "id": s["id"],
                           "label": s.get("name") or s["id"],
                           "level": "info", "detail": "90g'de hiç çağrılmadı"})
    for s in skills:
        if s.get("status") != "approved":
            continue
        total_items += 1
        n = u30["skills"].get(s["id"], 0)
        if u90["skills"].get(s["id"], 0) == 0:
            issues.append({"kind": "skill", "id": s["id"],
                           "label": " → ".join(s.get("tools") or [])[:60],
                           "level": "info", "detail": "hiç invoke edilmedi"})
        elif n >= 10:
            issues.append({"kind": "skill", "id": s["id"],
                           "label": " → ".join(s.get("tools") or [])[:60],
                           "level": "ok",
                           "detail": f"{n} başarılı kullanım — paketlenmeye değer"})
    score = 100
    for it in issues:
        score -= {"bad": 25, "warn": 10, "info": 3, "ok": 0}[it["level"]]
    score = max(0, score)

    out = {
        "window_days": 30,
        "usage": {**u30, "tool_calls_30d": tool_calls,
                  "daily_7d": daily},
        "unused_90d": unused,
        "duplicates": dups,
        "denials": denials,
        "health": {"score": score, "total": max(total_items, 1),
                   "issues": issues},
        "computed_at": now,
    }
    c.update({"t": now, "data": out})
    return out
