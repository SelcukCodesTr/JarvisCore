"""Sistem endpoint'leri — gpu, clipboard, watch, journal, activity.

app.py'den ayrıştırıldı; store/durum nesnelerine `_srv` üzerinden
tembel erişilir.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core import clipboard as _clipboard
from marjio.core import loadwatch as _loadwatch
from marjio.core import watchfolders as _watchfolders

router = APIRouter()


class WatchIn(BaseModel):
    path: str
    pattern: str = "*"
    recursive: bool = True


# ---------- sıcak klasörler (watch folders) ----------

@router.get("/api/gpu")
def gpu_status():
    """Tek GPU ucu — S21/F6: iki farklı şema çakışmasını giderir.

    Loadwatch (auto-pause) alanları korunur; durum grafiğinin beklediği
    `ok`/`util_pct`/`mem*_mb` alanları da eklenir. nvidia-smi yoksa
    loadwatch değerleri kullanılır.
    """
    st = _loadwatch.status()
    out = {"busy": st.get("busy"), "util": st.get("util"),
           "mem_used": st.get("mem_used"), "mem_total": st.get("mem_total"),
           "temp_c": st.get("temp_c"), "power_w": st.get("power_w"),
           "external_gpu": st.get("external_gpu") or [],
           "ts": st.get("ts"), "error": st.get("error"),
           "history": _loadwatch.history(60)}
    ok = not st.get("error")
    util, mu, mt = st.get("util"), st.get("mem_used"), st.get("mem_total")
    try:
        import subprocess
        raw = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        ).stdout.strip().splitlines()[0]
        u, mu_s, mt_s, t = [x.strip() for x in raw.split(",")][:4]
        util, mu, mt = int(u), int(mu_s), int(mt_s)
        out["temp_c"] = int(t)
        ok = True
    except Exception:
        pass
    out.update({"ok": ok, "util_pct": util,
                "mem_used_mb": mu, "mem_total_mb": mt})
    return out


@router.get("/api/clipboard")
def clipboard_history(limit: int = 20):
    return {"items": _clipboard.history(min(limit, 100)),
            "status": _clipboard.status()}


@router.post("/api/clipboard/clear")
def clipboard_clear():
    return {"ok": True, "cleared": _clipboard.clear()}


@router.get("/api/watch")
def watch_list():
    return {"watches": _watchfolders.list_watches()}


@router.post("/api/watch")
def watch_add(body: WatchIn):
    res = _watchfolders.add(body.path, pattern=body.pattern,
                            recursive=body.recursive)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "Eklenemedi"))
    _srv.journal.append("system", f"Watch folder: {body.path}",
                        data={"watch_id": res["watch"]["id"]})
    return res


@router.delete("/api/watch/{wid}")
def watch_remove(wid: str):
    if not _watchfolders.remove(wid):
        raise HTTPException(404, "İzleme kaydı yok")
    return {"ok": True}


@router.post("/api/watch/{wid}/toggle")
def watch_toggle(wid: str, enabled: bool = True):
    if not _watchfolders.set_enabled(wid, enabled):
        raise HTTPException(404, "İzleme kaydı yok")
    return {"ok": True}


@router.get("/api/watch/scan")
def watch_scan_now():
    """Anında tara — scheduler'ı beklemeden yeni dosyaları getir."""
    return {"events": _watchfolders.scan()}


# ---------- günlük ----------

@router.get("/api/journal")
def get_journal(limit: int = 100, hours: float = 0,
                before_ts: float = 0):
    since = time.time() - hours * 3600 if hours > 0 else None
    return {"entries": _srv.journal.tail(
        min(limit, 20000), since=since,
        before=before_ts or None)}


@router.get("/api/journal/hours")
def journal_hours(hours: float = 24):
    """Son N saatin saatlik tür dağılımı — durum paneli grafiği için
    bucket'lanmış özet. /api/journal?limit=20000 yerine dönen yük
    ~24 küçük obje; istemci 20k satır parse etmez."""
    hours = max(1.0, min(float(hours), 168.0))
    n = int(hours)
    now = time.time()
    cutoff = now - hours * 3600
    # security/policy_decision ayrı kovada, gerisi "act"
    cats = {"security": "sec", "policy_decision": "pol"}
    buckets = [{"sec": 0, "pol": 0, "act": 0} for _ in range(n)]
    total = secs = 0
    for e in _srv.journal.iter_all():
        try:
            ts = float(e.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if ts < cutoff:
            continue
        h = int((now - ts) // 3600)
        if h >= n:
            continue
        k = cats.get(e.get("kind") or "", "act")
        buckets[h][k] += 1
        total += 1
        if k == "sec":
            secs += 1
    # index 0 = içinde bulunulan saat; grafik eskiden yeniye çizer
    return {"buckets": buckets, "total": total, "secs": secs,
            "hours": hours}


_JOURNAL_ERR_RE = None
_JOURNAL_BENIGN_RE = None


def _journal_err_re():
    """Hata sinyali regex'i — tembel derlenir."""
    global _JOURNAL_ERR_RE
    if _JOURNAL_ERR_RE is None:
        import re
        _JOURNAL_ERR_RE = re.compile(
            r"hata|error|fail|exception|traceback|not defined|"
            r"çöktü|timeout|başarısız|failed", re.I)
    return _JOURNAL_ERR_RE


def _journal_benign_re():
    """Politika/şablon kaynaklı yanlış pozitifleri eler:
    araç adayı retleri (politika doğru çalışıyor), iç prompt'lar."""
    global _JOURNAL_BENIGN_RE
    if _JOURNAL_BENIGN_RE is None:
        import re
        _JOURNAL_BENIGN_RE = re.compile(
            r"adayı reddedildi|\[EK[Iİ]P|\[TAKIM|\[SWARM", re.I)
    return _JOURNAL_BENIGN_RE


_JSTATS_CACHE: dict = {"t": 0.0, "key": None, "data": None}
_JSTATS_TTL = 30.0    # günlük paneli her journal olayında çağırır —
                      # tam dosya taramasını 30sn'de birle


@router.get("/api/journal/stats")
def journal_stats(hours: int = 168, baseline_hours: int = 0):
    """R6 — son N saatin günlük istatistikleri: hata oranı, tür
    dağılımı, en sık hatalar, son hatalar. 'Kullanıcı patlattıkça
    öğrenen' görünürlük katmanı.

    baseline_hours > 0 ise aynı taramada ikinci (daha geniş) pencere
    de sayılır → 'baseline' alanı döner; anomali karşılaştırması
    için (son 1sa vs son 24sa gibi) tek geçişte iki pencere.
    Sonuç _JSTATS_TTL saniyeliğine önbelleklenir."""
    key = (int(hours), int(baseline_hours))
    c = _JSTATS_CACHE
    if c["data"] is not None and c["key"] == key \
            and time.time() - c["t"] < _JSTATS_TTL:
        return c["data"]
    cutoff = time.time() - max(1, hours) * 3600
    base_cut = (time.time() - max(1, baseline_hours) * 3600
                if baseline_hours else 0.0)
    err_re = _journal_err_re()
    benign_re = _journal_benign_re()
    total = errs = denials = 0
    b_total = b_errs = 0
    kinds: dict[str, int] = {}
    tops: dict[str, int] = {}
    recent: list[dict] = []
    for e in _srv.journal.iter_all():
        ts = float(e.get("ts") or 0)
        in_win = ts >= cutoff
        in_base = bool(base_cut) and ts >= base_cut
        if not in_win and not in_base:
            continue
        kind = str(e.get("kind") or "?")
        summary = str(e.get("summary") or "")
        is_err = bool(err_re.search(summary)) \
            and not benign_re.search(summary)
        data = e.get("data")
        if isinstance(data, dict):
            dec = data.get("decision")
            if isinstance(dec, dict) and dec.get("allowed") is False:
                if in_win:
                    denials += 1      # politika reddi — hata değil
                is_err = False
        if in_base:
            b_total += 1
            b_errs += 1 if is_err else 0
        if not in_win:
            continue
        total += 1
        kinds[kind] = kinds.get(kind, 0) + 1
        if not is_err:
            continue
        errs += 1
        tops[summary[:120]] = tops.get(summary[:120], 0) + 1
        recent.append({"ts": ts, "kind": kind,
                       "summary": summary[:200]})
    top = sorted(tops.items(), key=lambda x: -x[1])[:8]
    out = {"hours": hours, "entries": total, "errors": errs,
           "policy_denials": denials,
           "error_rate": round(errs / max(total, 1), 3),
           "kinds": kinds,
           "top_errors": [{"summary": s, "count": c}
                          for s, c in top],
           # iter_all eskiden yeniye gezer — SON 10 hata
           "recent_errors": recent[-10:]}
    if baseline_hours:
        out["baseline"] = {
            "hours": baseline_hours, "entries": b_total,
            "errors": b_errs,
            "error_rate": round(b_errs / max(b_total, 1), 3),
            "entries_per_hour": round(b_total / max(baseline_hours, 1), 2)}
    c.update({"t": time.time(), "key": key, "data": out})
    return out


_HEALTH_TREND_CACHE: dict = {"t": 0.0, "data": None}


@router.get("/api/health/trend")
def health_trend(hours: int = 24):
    """Sağlıksız tur trendi — kind="health" journal kayıtlarının
    (warn/bad turlar) saatlik dağılımı: sayı + ort. skor + kötü
    sayısı. Tam journal taraması pahalı → 60sn sunucu önbelleği."""
    hours = max(1, min(int(hours), 168))
    now = time.time()
    c = _HEALTH_TREND_CACHE
    if c["data"] and now - c["t"] < 60 \
            and c["data"].get("hours") == hours:
        return c["data"]
    cutoff = now - hours * 3600
    buckets: dict[int, dict] = {}
    for e in _srv.journal.iter_all():
        if e.get("kind") != "health":
            continue
        try:
            ts = float(e.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if ts < cutoff:
            continue
        h = int((now - ts) // 3600)
        if h >= hours:
            continue
        d = e.get("data") or {}
        b = buckets.setdefault(h, {"n": 0, "score": 0.0, "bad": 0})
        b["n"] += 1
        sc = d.get("score")
        if isinstance(sc, (int, float)):
            b["score"] += float(sc)
        if d.get("level") == "bad":
            b["bad"] += 1
    items = []
    for h in range(hours):
        b = buckets.get(h)
        items.append({
            "hour_ago": h,
            "n": b["n"] if b else 0,
            "avg_score": (round(b["score"] / b["n"])
                          if b and b["n"] else None),
            "bad": b["bad"] if b else 0})
    out = {"hours": hours, "items": items}
    _HEALTH_TREND_CACHE.update({"t": now, "data": out})
    return out


class FeedbackIn(BaseModel):
    text: str
    detail: str = ""


@router.post("/api/feedback")
def feedback(body: FeedbackIn):
    """Mesaj beğen/beğenme geri bildirimi — günlüğe 'feedback' kaydı düşer."""
    _srv.journal.append("feedback", body.text[:300],
                        data={"detail": body.detail[:500]})
    # O6 — olumlu/olumsuz sinyali hafıza konsolidasyonuna besle
    try:
        from marjio.core.memory_consolidation import record_feedback
        record_feedback("up" if body.text.strip().startswith("👍") else "down",
                        body.text, body.detail)
    except Exception:
        pass
    return {"ok": True}


# ---------- canlı işlem durumu ----------

@router.get("/api/activity")
def activity():
    """Süren arka plan işlemlerini döner (arayüz canlı durum çubuğu)."""
    now = time.time()
    with _srv._ACTIVITY_LOCK:
        stale = [k for k, v in _srv._ACTIVITIES.items()
                 if now - v["ts"] > 300]
        for k in stale:
            _srv._ACTIVITIES.pop(k, None)
        return {"items": [{"key": k, "text": v["text"]}
                          for k, v in _srv._ACTIVITIES.items()]}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
