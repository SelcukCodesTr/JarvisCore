"""Ajan çalışması (agentrun) gözlemlenebilirlik endpoint'leri.

Canlı adım planı, zaman çizelgesi, sonuç raporu ve adım kontrolü için
SSE-free JSON uçları. Store'a `_srv` üzerinden tembel erişilir; testler
``get_store`` üzerinden sahte depo enjekte edebilir. Router burada yalnızca
tanımlanır — ana app'e kayıt (include_router) üst katmanın işidir.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core.agentruns import VALID_STATUS
from marjio.core.runreport import build_result_report, build_timeline

router = APIRouter()

# İş birliğine dayalı (cooperative) adım bayrakları — kalıcı depoya
# yazılamadığında bile UI'ın aynı tur içinde bayrağı görebilmesi için.
# Anahtar: (run_id, step_index) → {skipped: bool, cancelled: bool}
_STEP_FLAGS: dict[tuple[str, int], dict[str, bool]] = {}

# Tamamlanmış sayılan durumlar — SSE poll için "done" hesabı.
_DONE_STATUSES = {"done", "failed", "interrupted"}
_VALID_VOTES = {"up", "down"}


def get_store():
    """Aktif çalışma deposunu döner (önce `_srv`, sonra modül fallback).

    Bu projede store ``agentruns.runs`` olarak durur; parent istersen
    ``_srv.agent_runs`` / ``_srv.runs`` attribute'larını tanımlayabilir —
    her ikisi de desteklenir. Testler bu fonksiyonu monkeypatch'ler.
    """
    for name in ("agent_runs", "runs"):
        candidate = getattr(_srv, name, None)
        if candidate is not None and hasattr(candidate, "get") \
                and hasattr(candidate, "list"):
            return candidate
    from marjio.core import agentruns as _agentruns
    return _agentruns.runs


def _get_journal():
    """Journal nesnesi — testlerde kolayca değiştirilebilir."""
    return getattr(_srv, "journal", None)


def _persist(rid: str, mutate: Callable[[dict], None]) -> bool:
    """Depanın kendi kaydetme mekanizmasıyla kaydı günceller.

    ``AgentRuns._load/_save`` çifti desteklenir. Depo böyle bir arayüz
    sunmuyorsa False döner; çağıran bellek içi fallback'i kullanır.
    """
    store = get_store()
    try:
        loader = getattr(store, "_load", None)
        saver = getattr(store, "_save", None)
        if callable(loader) and callable(saver):
            data = loader()
            runs = data.get("runs") if isinstance(data, dict) else None
            if not isinstance(runs, dict):
                return False
            record = runs.get(rid)
            if not isinstance(record, dict):
                return False
            mutate(record)
            saver(data)
            return True
        # Alternatif: depo doğrudan güncelleme metodu sunuyor olabilir.
        for name in ("update", "patch"):
            fn = getattr(store, name, None)
            if callable(fn):
                fn(rid, mutate)
                return True
    except Exception:
        return False
    return False


def _run_or_404(rid: str) -> dict:
    run = get_store().get(rid)
    if not isinstance(run, dict):
        raise HTTPException(404, "Çalışma kaydı yok")
    return run


def _steps_of(run: dict) -> list[dict]:
    for key in ("progress", "steps", "plan"):
        value = run.get(key)
        if isinstance(value, list):
            return value
    return []


def _overlay_flags(rid: str, steps: list[dict]) -> list[dict]:
    """Bellekteki skip/cancel bayraklarını adımların üzerine uygular."""
    out: list[dict] = []
    for idx, step in enumerate(steps):
        item = dict(step) if isinstance(step, dict) else {"tool": str(step)}
        flags = _STEP_FLAGS.get((rid, idx))
        if flags:
            item.update(flags)
        out.append(item)
    return out


@router.get("/api/agentruns")
def agentruns_list(status: str | None = None, limit: int = 50,
                   kind: str | None = None):
    """Çalışma kayıtlarını listeler (en yeni önce).
    kind: chat | routine | team | swarm — kaynak filtresi."""
    limit = max(1, min(int(limit), 200))
    runs = get_store().list(status=status or None, limit=limit)
    if kind:
        runs = [r for r in (runs or [])
                if str(r.get("kind") or "chat") == kind]
    return {"runs": list(runs or [])}


@router.get("/api/agentruns/stats")
def agentruns_stats():
    """Çalışma istatistikleri — başarı oranı, süre, araç/hata özeti."""
    from collections import Counter
    runs = list(get_store().list(limit=500) or [])
    by_status: Counter = Counter()
    by_kind: Counter = Counter()
    tools: Counter = Counter()
    errors: Counter = Counter()
    durs = []
    recent_fail = []
    for r in runs:
        st = str(r.get("status") or "?")
        by_status[st] += 1
        by_kind[str(r.get("kind") or "chat")] += 1
        c = r.get("created_at")
        e = r.get("ended_at")
        if c and e and e > c:
            durs.append(e - c)
        if st in ("failed", "interrupted"):
            err = str(r.get("error") or "")[:80]
            if err:
                errors[err] += 1
            recent_fail.append({
                "id": r.get("id"), "message": str(
                    r.get("message") or "")[:90],
                "status": st, "error": err,
                "ts": r.get("created_at")})
        for s in (r.get("progress") or []):
            if isinstance(s, dict) and s.get("tool"):
                tools[str(s["tool"])] += 1
    closed = by_status.get("done", 0) + by_status.get("failed", 0)
    return {
        "total": len(runs),
        "by_status": dict(by_status),
        "by_kind": dict(by_kind),
        "running": by_status.get("running", 0),
        "success_rate": (round(by_status.get("done", 0) / closed * 100)
                         if closed else None),
        "avg_duration_s": (round(sum(durs) / len(durs), 1)
                           if durs else None),
        "top_tools": tools.most_common(6),
        "top_errors": [[k, v] for k, v in errors.most_common(4)],
        "recent_failures": recent_fail[:5],
    }


@router.get("/api/agentruns/{rid}")
def agentruns_detail(rid: str):
    """Tek çalışmanın tam kaydı + zaman çizelgesi + sonuç raporu."""
    run = _run_or_404(rid)
    events = run.get("events")
    if not isinstance(events, list):
        events = []
    timeline = build_timeline(run, events)
    timeline["steps"] = _overlay_flags(rid, timeline["steps"])
    report = build_result_report(events, stats=run.get("report_stats"))

    # Maliyet/token tahmini — mesaj + adım çıktıları üzerinden kaba
    # sayım (~3 karakter/token); fiyat routing.PRICE_USD önekiyle.
    prog = run.get("progress") or []
    est_tokens = (len(str(run.get("message") or ""))
                  + sum(len(str(s.get("out") or ""))
                        for s in prog if isinstance(s, dict))) // 3
    est_cost = 0.0
    try:
        from marjio.core.routing import ROUTING as _rt
        per_m = _rt.model_cost(str(run.get("model") or ""),
                               default=0.0)
        est_cost = round(est_tokens / 1e6 * per_m, 4)
    except Exception:  # noqa: BLE001
        pass

    # Deneme zinciri — resume_of bağıyla önceki/sonraki kayıtlar
    chain_prev = run.get("resume_of") or None
    chain_next = [str(r.get("id"))
                  for r in (get_store().list(limit=200) or [])
                  if r.get("resume_of") == rid]

    # Run öncesi en yakın snapshot — "geri dönüş noktası" bağı
    nearest_snap = None
    try:
        from marjio.core import snapshots as _snaps  # noqa: PLC0415
        created = float(run.get("created_at") or 0)
        before = [s for s in (_snaps._load() or [])
                  if float(s.get("ts") or 0) <= created]
        if before:
            s = max(before, key=lambda x: float(x.get("ts") or 0))
            nearest_snap = {"name": s.get("name"), "ts": s.get("ts"),
                            "id": s.get("id")}
    except Exception:  # noqa: BLE001
        pass

    # Run state dosyası — run_agent her tur öncesi STATE.md yazar
    # (v2.4.0 context yönetimi); detay görünümünde gösterilebilir.
    state_md = None
    try:
        from marjio.core import agentruns as _agm  # noqa: PLC0415
        sf = _agm.DATA / "runstate" / rid / "STATE.md"
        if sf.exists():
            state_md = sf.read_text(encoding="utf-8")[:8000]
    except Exception:  # noqa: BLE001
        pass

    return {**run, "timeline": timeline, "report": report,
            "est": {"tokens": est_tokens, "cost_usd": est_cost},
            "chain": {"prev": chain_prev, "next": chain_next},
            "nearest_snapshot": nearest_snap,
            "state_md": state_md}


@router.delete("/api/agentruns/{rid}")
def agentruns_delete(rid: str):
    """Tek çalışma kaydını siler."""
    store = get_store()
    fn = getattr(store, "remove", None)
    if callable(fn):
        if fn(rid):
            return {"ok": True}
        raise HTTPException(404, "Çalışma kaydı yok")
    # Depo remove sunmuyorsa _load/_save ile dene
    try:
        loader = getattr(store, "_load", None)
        saver = getattr(store, "_save", None)
        if callable(loader) and callable(saver):
            data = loader()
            runs = data.get("runs") if isinstance(data, dict) else None
            if isinstance(runs, dict) and rid in runs:
                del runs[rid]
                saver(data)
                return {"ok": True}
    except Exception:
        pass
    raise HTTPException(404, "Çalışma kaydı yok")


class CleanupIn(BaseModel):
    statuses: list[str] = []
    older_than_days: float | None = None


@router.get("/api/agentruns/{rid}/checkpoints")
def agentruns_checkpoints(rid: str):
    """Run'ın dosya checkpoint manifest'i — write/edit öncesi
    snapshot'lar + run_command git-dirty kayıtları (v2.4.0 Faz 2).
    rid aynı zamanda konuşma-id anahtarı olarak da kullanılabilir
    (checkpoint'ler agentrun id'siyle, fallback konuşma id'siyle
    saklanır)."""
    from marjio.core import checkpoints as _ck  # noqa: PLC0415
    return _ck.list_run(rid)


class CheckpointRestoreIn(BaseModel):
    index: int | None = None   # None → tüm snapshot'ları geri yükle


@router.post("/api/agentruns/{rid}/checkpoints/restore")
def agentruns_checkpoint_restore(rid: str, body: CheckpointRestoreIn):
    """Checkpoint'leri geri yükler — index verilmezse run öncesi
    hale toplu dönüş; yeni oluşturulan dosyalar silinir."""
    from marjio.core import checkpoints as _ck  # noqa: PLC0415
    out = _ck.restore(rid, index=body.index)
    if not out["restored"] and not out["deleted"] \
            and not out["errors"]:
        raise HTTPException(404, "Checkpoint kaydı yok")
    return {"ok": True, **out}


@router.post("/api/agentruns/cleanup")
def agentruns_cleanup(body: CleanupIn):
    """Filtreye uyan kayıtları toplu siler.

    En az bir filtre zorunlu — korumasız 'hepsini sil' kasıtsız
    veri kaybı yaratmasın."""
    statuses = {str(s) for s in (body.statuses or [])
                if str(s) in VALID_STATUS}
    days = body.older_than_days
    if not statuses and days is None:
        raise HTTPException(400, "En az bir filtre gerekli "
                            "(statuses veya older_than_days)")
    store = get_store()
    fn = getattr(store, "remove_many", None)
    if callable(fn):
        n = fn(statuses=statuses or None,
               older_than_days=days)
    else:
        # Fallback: _load/_save ile aynı filtre
        loader = getattr(store, "_load", None)
        saver = getattr(store, "_save", None)
        if not (callable(loader) and callable(saver)):
            raise HTTPException(503, "Depo silme desteklemiyor")
        data = loader()
        runs = data.get("runs") if isinstance(data, dict) else {}
        cutoff = (time.time() - days * 86400) if days else None
        drop = [k for k, r in (runs or {}).items()
                if (not statuses or str(r.get("status")) in statuses)
                and (cutoff is None
                     or (r.get("created_at") or 0) < cutoff)]
        for k in drop:
            runs.pop(k, None)
        saver(data)
        n = len(drop)
    return {"ok": True, "removed": n}


@router.get("/api/agentruns/{rid}/events")
def agentruns_events(rid: str):
    """SSE'siz yoklama uçu — UI adım adım ilerlemeyi buradan okur."""
    run = _run_or_404(rid)
    timeline = build_timeline(run)
    steps = _overlay_flags(rid, timeline["steps"])
    return {
        "steps": steps,
        "done": str(run.get("status") or "") in _DONE_STATUSES,
        "status": str(run.get("status") or ""),
    }


def _set_step_flag(rid: str, idx: int, flag: str) -> dict:
    run = _run_or_404(rid)
    steps = _steps_of(run)
    if idx < 0 or idx >= len(steps):
        raise HTTPException(404, "Adım yok")
    step = steps[idx]
    if not isinstance(step, dict):
        step = {"tool": str(step)}
        steps[idx] = step

    key = (rid, idx)
    flags = dict(_STEP_FLAGS.get(key) or {})
    flags[flag] = True
    _STEP_FLAGS[key] = flags

    def mutate(record: dict) -> None:
        for field in ("progress", "steps", "plan"):
            values = record.get(field)
            if isinstance(values, list) and idx < len(values):
                target = values[idx]
                if isinstance(target, dict):
                    target[flag] = True
                else:
                    values[idx] = {"tool": str(target), flag: True}
                break

    _persist(rid, mutate)
    step = dict(step)
    step[flag] = True
    return step


@router.post("/api/agentruns/{rid}/steps/{idx}/skip")
def agentruns_step_skip(rid: str, idx: int):
    """Adımı atla (iş birliği bayrağı — çalışan kod kontrol eder)."""
    return {"ok": True, "step": _set_step_flag(rid, idx, "skipped")}


@router.post("/api/agentruns/{rid}/steps/{idx}/cancel")
def agentruns_step_cancel(rid: str, idx: int):
    """Adımı iptal et (iş birliği bayrağı — çalışan kod kontrol eder)."""
    return {"ok": True, "step": _set_step_flag(rid, idx, "cancelled")}


class PlanIn(BaseModel):
    steps: list[str] = []
    extend: bool = False


@router.put("/api/agentruns/{rid}/plan")
def agentruns_plan_update(rid: str, body: PlanIn):
    """Adım planını değiştir veya mevcut planın üzerine ekle."""
    _run_or_404(rid)
    labels = [str(s)[:200] for s in (body.steps or [])]

    result: dict[str, Any] = {"plan": []}

    def mutate(record: dict) -> None:
        old = record.get("plan")
        base = list(old) if isinstance(old, list) else []
        if body.extend:
            base.extend(labels)
        else:
            base = labels
        record["plan"] = base
        result["plan"] = list(base)

    if not _persist(rid, mutate):
        # Depo kaydedemiyorsa en azından yanıt tutarlı olsun.
        result["plan"] = labels
    return {"ok": True, **result}


class FeedbackIn(BaseModel):
    vote: str = "up"
    detail: str = ""


def _note_importance(rid: str, vote: str) -> None:
    """Hafıza konsolidasyonunda önem kancası varsa best-effort çağırır."""
    candidates: list[Any] = []
    consolidator = getattr(_srv, "memory_consolidator", None)
    candidates.append(getattr(consolidator, "note_importance", None))
    candidates.append(getattr(_srv, "note_importance", None))
    try:
        from marjio.core import memory_consolidation as _mc
        candidates.append(getattr(_mc, "note_importance", None))
    except Exception:
        pass
    for fn in candidates:
        if not callable(fn):
            continue
        try:
            fn(rid, vote=vote)
            return
        except TypeError:
            try:
                fn(rid, vote)
                return
            except Exception:
                pass
        except Exception:
            pass


@router.post("/api/agentruns/{rid}/feedback")
def agentruns_feedback(rid: str, body: FeedbackIn):
    """Çalışma geri bildirimini journal'a 'feedback' olarak yazar."""
    _run_or_404(rid)
    vote = str(body.vote or "").strip().lower()
    if vote not in _VALID_VOTES:
        raise HTTPException(400, "vote 'up' veya 'down' olmalı")
    journal = _get_journal()
    if journal is None or not hasattr(journal, "append"):
        raise HTTPException(503, "Journal kullanılamıyor")
    journal.append(
        "feedback",
        f"Çalışma {rid} geri bildirimi: {vote}",
        data={"run_id": rid, "vote": vote,
              "detail": str(body.detail or "")[:500]},
    )
    _note_importance(rid, vote)
    return {"ok": True}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
