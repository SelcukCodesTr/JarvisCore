"""Model envanteri/yönetimi endpoint'leri — app.py'den ayrıştırıldı."""

from __future__ import annotations

import json
import time as _time
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from marjio.core.models import HardwareProbe
from marjio.policy.model import Action, ActionType
from marjio.server.schemas import ModelAddIn, ModelStartIn  # noqa: F401 — C16: app import'u tetiklemez

router = APIRouter()

# llm/ollama status() ağ problarına gider (~2sn) — kısa TTL cache.
# Obje kimliği saklanır: monkeypatch/test'te srv.llm değişirse cache ıskalar.
_STATUS_TTL = 8.0
_status_cache: dict = {}
_MGR_TTL = 10.0
_mgr_cache: dict = {"t": 0.0, "data": None}


def _cached_status(name: str):
    obj = getattr(_srv, name)
    ent = _status_cache.get(name)
    now = _time.time()
    if ent and ent[0] is obj and now - ent[1] < _STATUS_TTL:
        return ent[2]
    val = obj.status()
    _status_cache[name] = (obj, now, val)
    return val


def _invalidate_caches():
    _status_cache.clear()
    _mgr_cache["t"] = 0.0
    _mgr_cache["data"] = None


@router.get("/api/models")
def list_models(refresh: bool = False, extra: str = ""):
    found = _srv.models.scan_roots(_srv.MODEL_ROOTS, refresh=refresh)
    if extra:
        found += _srv.models.scan_directory(extra, refresh=refresh)
    # llm/ollama status() ağ problarına gider (~2sn) — paralel sor.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_llm = ex.submit(_cached_status, "llm")
        f_ol = ex.submit(_cached_status, "ollama")
        f_hw = ex.submit(HardwareProbe.report)
        llm_st, ol_st, hw = f_llm.result(), f_ol.result(), f_hw.result()
    gpu = hw.get("gpu") or {}
    active = _srv._active_model(prefer_chat=True)
    scanned = _srv.models.annotate_scanned(
        found, ram_gb=hw.get("ram_gb") or 0,
        vram_gb=gpu.get("vram_gb") or 0,
        overcommit=bool(_srv.settings.get(
            "models", "allow_overcommit", False)))
    return {
        "inventory": [r.to_dict() for r in _srv.models.all()],
        "model_roots": _srv.MODEL_ROOTS,
        "scanned": scanned,
        "llm": llm_st,
        "ollama": ol_st,
        "active_model": active.name if active else None,
        "hardware": hw,
    }


@router.get("/api/models/scan")
def scan_models_path(path: str = "", refresh: bool = False):
    """Özel klasörde GGUF taraması — salt-okunur öneri listesi.

    Sonuçlar 120sn önbelleklenir; refresh=true önbelleği atlar."""
    if not path.strip():
        raise HTTPException(400, "path gerekli")
    # MODEL_ROOTS dışı tarama — dosya listesi zaten dönüyor; audit
    # için journal'a not düşülür (salt-okunur, politika kapısı yok).
    try:
        import os
        ap = os.path.normcase(os.path.abspath(path))
        roots = [os.path.normcase(os.path.abspath(r))
                 for r in _srv.MODEL_ROOTS]
        if not any(ap == r or ap.startswith(r + os.sep)
                   for r in roots):
            _srv.journal.append(
                "model", f"MODEL_ROOTS dışı klasör tarandı: {path}")
    except Exception:  # noqa: BLE001 — audit opsiyonel
        pass
    found = _srv.models.scan_directory(path, refresh=refresh)
    hw = HardwareProbe.report()
    gpu = hw.get("gpu") or {}
    return {"scanned": _srv.models.annotate_scanned(
        found, ram_gb=hw.get("ram_gb") or 0,
        vram_gb=gpu.get("vram_gb") or 0,
        overcommit=bool(_srv.settings.get(
            "models", "allow_overcommit", False)))}


@router.post("/api/models/ollama/start")
def ollama_start():
    _invalidate_caches()
    result = _srv.ollama.ensure_running(wait=30.0)
    _srv.journal.append("model", "Ollama çalışma zamanı başlatma isteği",
                        data=result)
    if not result.get("ok"):
        raise HTTPException(500, result.get("error", "Başlatılamadı"))
    return result


@router.post("/api/models/ollama/sync")
def ollama_sync():
    _invalidate_caches()
    """Ollama'daki modelleri envantere öneri olarak ekler."""
    st = _srv.ollama.status()
    if not st["reachable"]:
        started = _srv.ollama.ensure_running()
        if not started.get("ok"):
            raise HTTPException(500, started.get("error", "Ollama açılamadı"))
    added = _srv.ollama.sync_inventory(_srv.models)
    _srv.journal.append("model",
                        f"Ollama envanter senkronu: {len(added)} yeni kayıt",
                        data={"added": [a["id"] for a in added]})
    return {"added": added,
            "total_ollama": len(_srv.ollama.list_models())}


@router.post("/api/models/add")
def add_model(body: ModelAddIn):
    _invalidate_caches()
    # docs/06: ekleme her zaman onay kapısından geçer
    action = Action(type=ActionType.MODEL_MANAGE,
                    detail=f"add {body.name}", approved=True)
    decision = _srv.engine.evaluate(action)
    if not decision.allowed:
        _srv._journal_decision(action, decision)
        raise HTTPException(403, decision.reason)
    rec = _srv.models.add(body.name, body.path, license=body.license,
                          tasks=body.tasks, notes=body.notes,
                          size_bytes=body.size_bytes, backend=body.backend,
                          runtime_ref=body.runtime_ref,
                          profile=body.profile)
    _srv.journal.append("model",
                        f"Model envantere eklendi: {body.name}",
                        data={"model_id": rec.id, "path": body.path,
                              "backend": body.backend})
    return rec.to_dict()


@router.post("/api/models/{mid}/enable")
def enable_model(mid: str, enabled: bool = True):
    _invalidate_caches()
    action = Action(type=ActionType.MODEL_MANAGE,
                    detail=f"{'enable' if enabled else 'disable'} {mid}",
                    approved=True)
    decision = _srv.engine.evaluate(action)
    if not decision.allowed:
        raise HTTPException(403, decision.reason)
    if not _srv.models.set_enabled(mid, enabled):
        raise HTTPException(404, "Model bulunamadı")
    _srv.journal.append("model",
                        f"Model {'etkinleştirildi' if enabled else 'devre dışı'}: {mid}")
    return {"id": mid, "enabled": enabled}


class ModelActiveIn(BaseModel):
    model_id: str


@router.post("/api/models/active")
def set_active_model(body: ModelActiveIn):
    _invalidate_caches()
    """Aktif modeli değiştirir (envanter kaydı + active_model.json)."""
    rec = _srv.models.get(body.model_id)
    if not rec:
        raise HTTPException(404, "Model bulunamadı")
    action = Action(type=ActionType.MODEL_MANAGE,
                    detail=f"activate {rec.id}", approved=True)
    decision = _srv.engine.evaluate(action)
    if not decision.allowed:
        raise HTTPException(403, decision.reason)
    if not rec.enabled:
        _srv.models.set_enabled(rec.id, True)
    _srv._set_active_id(rec.id)
    _srv.journal.append("model",
                        f"Aktif model değiştirildi: {rec.name}",
                        data={"model_id": rec.id})
    return {"ok": True, "active": rec.name}


@router.post("/api/models/{mid}/profile")
def set_model_profile(mid: str, profile: str = "dengeli"):
    _invalidate_caches()
    """Modelin performans profilini ayarla (hizli|dengeli|derin|izole)."""
    if profile not in ("hizli", "dengeli", "derin", "izole"):
        raise HTTPException(400, "Geçersiz profil")
    rec = _srv.models.get(mid)
    if not rec:
        raise HTTPException(404, "Model bulunamadı")
    records = _srv.models._load()
    for r in records:
        if r.get("id") == mid:
            r["profile"] = profile
    _srv.models._save(records)
    _srv.journal.append("model", f"Profil ayarlandı: {mid} → {profile}")
    return {"id": mid, "profile": profile}


@router.post("/api/models/{mid}/alias")
def set_model_alias(mid: str, alias: str = ""):
    _invalidate_caches()
    """Modelin kullanıcı takma adını ayarla (boş = temizle).

    Takma ad `/model <ad>` sorgusunda birebir eşleşince diğer tüm
    adayları ezer — belirsiz model adlarında tek kelimelik komut
    yazılabilir ('hızlı', 'kodcu' gibi)."""
    rec = _srv.models.get(mid)
    if not rec:
        raise HTTPException(404, "Model bulunamadı")
    alias = alias.strip()[:60]
    _srv.models.set_alias(mid, alias)
    _srv.journal.append("model",
                        f"Takma ad ayarlandı: {mid} → {alias or '(temizlendi)'}")
    return {"id": mid, "alias": alias}


@router.delete("/api/models/{mid}")
def remove_model(mid: str):
    _invalidate_caches()
    """Envanter kaydını siler — dosyaya dokunmaz, yalnızca kaydı kaldırır."""
    rec = _srv.models.get(mid)
    if not rec:
        raise HTTPException(404, "Model bulunamadı")
    action = Action(type=ActionType.MODEL_MANAGE,
                    detail=f"remove {mid}", approved=True)
    decision = _srv.engine.evaluate(action)
    if not decision.allowed:
        raise HTTPException(403, decision.reason)
    if not _srv.models.remove(mid):
        raise HTTPException(404, "Model bulunamadı")
    _srv.journal.append("model",
                        f"Model envanterden silindi: {rec.name}",
                        data={"model_id": mid, "path": rec.path})
    return {"ok": True, "removed": mid}


@router.post("/api/models/{mid}/unload")
def unload_model(mid: str):
    _invalidate_caches()
    """Modeli bellekten boşalt (llama-server kapat / ollama keep_alive=0)."""
    rec = _srv.models.get(mid)
    if not rec:
        raise HTTPException(404, "Model bulunamadı")
    if rec.backend == "gguf":
        # Yüklü modelle eşleşmezse sunucuyu kapatma — başka modelin
        # belleğini yanlışlıkla boşaltma.
        loaded = _srv.llm.loaded_model()
        if loaded and Path(str(loaded)).name != Path(rec.path).name:
            raise HTTPException(
                409, f"Bellekte '{Path(str(loaded)).name}' yüklü — "
                     f"önce onu boşaltın")
        result = _srv.llm.stop()
        _srv.journal.append("model", f"Model boşaltıldı: {mid}",
                            data=result)
        return result
    if rec.backend != "ollama":
        raise HTTPException(400, "Desteklenmeyen backend")
    result = _srv.ollama.unload(_srv._ollama_model_name(rec))
    _srv.journal.append("model", f"Model boşaltıldı: {mid}", data=result)
    return result


@router.post("/api/models/start")
def start_model(body: ModelStartIn):
    _invalidate_caches()
    rec = _srv.models.get(body.model_id)
    if not rec:
        raise HTTPException(404, "Model bulunamadı")
    if not rec.enabled:
        raise HTTPException(400, "Model önce etkinleştirilmeli")
    if rec.backend == "ollama":
        st = _srv.ollama.ensure_running(wait=30.0)
        if not st.get("ok"):
            raise HTTPException(500, st.get("error", "Ollama açılamadı"))
        name = _srv._ollama_model_name(rec)
        w = _srv.ollama.warmup(name)
        _srv.journal.append("model",
                            f"Ollama modeli belleğe alınıyor: {name}",
                            data={"has_error": "error" in w})
        return {"ok": "error" not in w, "backend": "ollama", "model": name,
                "warmup": w if "error" in w else "yüklendi"}
    # gguf → llama.cpp: dosyayı doğrula, belleğe sığdığını kontrol et,
    # sunucuyu modeliyle başlat
    if not Path(rec.path).exists():
        raise HTTPException(400, f"Model dosyası bulunamadı: {rec.path}")
    fit_warn = _srv._model_fit_warning(rec)
    if fit_warn:
        raise HTTPException(400, fit_warn)
    _la = _srv._load_args(rec.path,
                          ctx_override=getattr(rec, "ctx_size", 0) or None)
    _ngl = (body.n_gpu_layers if body.n_gpu_layers is not None
            else _la["n_gpu_layers"])
    _ctx = body.ctx_size or _la["ctx_size"]
    result = _srv.llm.ensure_model(rec.path, n_gpu_layers=_ngl,
                                   ctx_size=_ctx,
                                   extra_args=_la["extra_args"])
    ctx_warn = _srv._ctx_fit_warning(rec, _ctx)
    _srv.journal.append("model", f"Model başlatma: {rec.name}",
                        data={"ok": result.get("ok"),
                              "error": result.get("error")})
    if not result.get("ok"):
        raise HTTPException(500, result.get("error", "Başlatılamadı"))
    out = {"ok": True, "backend": "llama.cpp", "model": rec.name,
           "loaded_model": rec.path, "status": result.get("status")}
    if ctx_warn:
        out["warning"] = ctx_warn
    return out


@router.post("/api/models/stop")
def stop_model():
    _invalidate_caches()
    return _srv.llm.stop()


class BenchIn(BaseModel):
    model_ids: list[str]
    max_tokens: int = 96


_BENCH_PROMPT = [
    {"role": "user", "content":
     "Sadece şu sayıları virgülle yaz, başka hiçbir şey ekleme: "
     "birden yirmiye kadar Türkçe sayıların İngilizcesi."}]


def _bench_run(model_ids: list[str], max_tokens: int,
               progress=None) -> list[dict]:
    """Kıyaslama çekirdeği — her modeli sırayla belleğe alır,
    sabit prompt gönderir, süre + token hızını ölçer, önceki
    modeli geri yükler. progress(i, name, total) verilirse her
    model öncesi çağrılır (job detail güncellemesi için)."""
    _invalidate_caches()
    import time as _t
    _lm = getattr(_srv.llm, "loaded_model", None)
    prev_path = _lm() if callable(_lm) else None
    prev_active = _srv._active_model(prefer_chat=True)
    results = []
    for mi, mid in enumerate(model_ids):
        rec = _srv.models.get(mid)
        if progress:
            try:
                progress(mi + 1, getattr(rec, "name", None) or mid,
                         len(model_ids))
            except Exception:
                pass
        if not rec or rec.backend != "gguf":
            results.append({"id": mid, "ok": False,
                            "error": "gguf model değil veya yok"})
            continue
        if not Path(rec.path).exists():
            results.append({"id": mid, "ok": False, "error": "dosya yok"})
            continue
        warn = _srv._model_fit_warning(rec)
        if warn:
            results.append({"id": mid, "ok": False, "error": warn})
            continue
        t0 = _t.time()
        load = _srv.llm.ensure_model(rec.path)
        if not load.get("ok"):
            results.append({"id": mid, "ok": False,
                            "error": load.get("error", "yüklenemedi")})
            continue
        load_s = _t.time() - t0
        t1 = _t.time()
        r = _srv.llm.chat(_BENCH_PROMPT, max_tokens=max_tokens,
                          temperature=0.0)
        gen_s = _t.time() - t1
        usage = r.get("usage") or {}
        ct = usage.get("completion_tokens") or 0
        results.append({
            "id": mid, "name": rec.name, "ok": bool(r.get("ok")),
            "load_s": round(load_s, 1), "gen_s": round(gen_s, 2),
            "completion_tokens": ct,
            "tok_s": round(ct / gen_s, 1) if gen_s > 0 and ct else None,
            "reply": (r.get("reply") or "")[:120],
            "error": r.get("error")})
        _srv.journal.append("model", f"Benchmark: {rec.name}",
                            data={"tok_s": results[-1].get("tok_s"),
                                  "load_s": round(load_s, 1)})
        try:
            from marjio.core.routing import routing as _rt  # noqa: PLC0415
            _rt.set_bench(mid, results[-1].get("tok_s"))
        except Exception:  # noqa: BLE001 — hız hafızası opsiyonel
            pass
    if prev_path:
        try:
            _srv.llm.ensure_model(prev_path)
        except Exception:
            pass
    if prev_active:
        _srv._set_active_id(prev_active.id)
    # Son kıyaslama damgası — öneri motoru tazeliği buradan okur
    # (istemci localStorage'ı backend göremez).
    try:
        (_srv.DATA / "last_bench.json").write_text(json.dumps(
            {"ts": _t.time(), "results": results},
            ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return results


@router.get("/api/bench/last")
def bench_last():
    """Son kıyaslama sonucu — `data/last_bench.json` (gece
    kıyaslaması dahil; istemci localStorage'ı bunu göremez)."""
    try:
        d = json.loads((_srv.DATA / "last_bench.json")
                       .read_text(encoding="utf-8"))
        return {"ts": float(d.get("ts") or 0),
                "results": d.get("results") or []}
    except Exception:  # noqa: BLE001
        return {"ts": 0, "results": []}


@router.post("/api/bench")
def bench_models(body: BenchIn):
    """Senkron kıyaslama — test/geriye uyumluluk için korunur;
    UI /api/bench/start + /api/bench/{jid} kullanır."""
    if not 1 <= len(body.model_ids) <= 4:
        raise HTTPException(400, "1-4 model seçin")
    return {"results": _bench_run(body.model_ids, body.max_tokens)}


# Async kıyaslama — sonuçlar son 5 iş için bellekte tutulur;
# /api/bench/{jid} durum + sonucu döner. UI dakikalarca süren
# senkron POST'ta takılı kalmasın diye job'a taşındı.
_BENCH_RESULTS: dict[str, list] = {}
_BENCH_ORDER: list[str] = []


def _bench_worker(jid: str, model_ids: list[str],
                  max_tokens: int) -> bool:
    from marjio.core import jobs as _jobs

    def _prog(i: int, name: str, total: int) -> None:
        _jobs.update(jid, detail=f"{i}/{total} kıyaslanıyor: {name}")

    results = _bench_run(model_ids, max_tokens, progress=_prog)
    _BENCH_RESULTS[jid] = results
    _BENCH_ORDER.append(jid)
    while len(_BENCH_ORDER) > 5:
        _BENCH_RESULTS.pop(_BENCH_ORDER.pop(0), None)
    return True


@router.post("/api/bench/start")
def bench_start(body: BenchIn):
    """Kıyaslamayı arka plan işi olarak başlatır — job kaydı
    /api/jobs'ta da görünür (Canlı Durum 'iş' listesi)."""
    if not 1 <= len(body.model_ids) <= 4:
        raise HTTPException(400, "1-4 model seçin")
    from marjio.core import jobs as _jobs
    names = ", ".join(str(m)[:24] for m in body.model_ids[:2])
    jid = _jobs.start("bench", f"Model kıyaslama: {names}",
                      _bench_worker, model_ids=list(body.model_ids),
                      max_tokens=body.max_tokens)
    _srv.journal.append("model", f"Kıyaslama başlatıldı: {names}",
                        data={"job_id": jid})
    return {"job_id": jid}


@router.get("/api/bench/{jid}")
def bench_status(jid: str):
    """Kıyaslama işi durumu — bitince 'results' da döner."""
    from marjio.core import jobs as _jobs
    job = next((j for j in _jobs.list_jobs(limit=500)
                if j.get("id") == jid), None)
    if not job:
        raise HTTPException(404, "Kıyaslama işi yok")
    out = {"job_id": jid, "status": job.get("status"),
           "detail": job.get("detail") or ""}
    if jid in _BENCH_RESULTS:
        out["results"] = _BENCH_RESULTS[jid]
    return out


@router.get("/api/telemetry")
def telemetry():
    """Canlı telemetri: RAM, GPU (VRAM/sıcaklık/kullanım), token hızları."""
    from marjio.core.telemetry import snapshot
    st = _srv.llm.status()
    return snapshot(_srv.llm.base_url if st.get("reachable") else None,
                    st)


@router.get("/api/models/manager")
def models_manager():
    """Model Yöneticisi — her model için VRAM/RAM yerleşim planı."""
    now = _time.time()
    if _mgr_cache["data"] is not None and now - _mgr_cache["t"] < _MGR_TTL:
        return _mgr_cache["data"]
    from marjio.core.model_manager import manager_report
    from marjio.core.routing import routing as _rt  # noqa: PLC0415
    active = _srv._active_model(prefer_chat=True)
    data = manager_report(
        _srv.models.all(),
        ctx_size=int(_srv.settings.get("models", "ctx_size", 8192)),
        active_id=active.id if active else None,
        loaded_path=_srv.llm.loaded_model(),
        bench=_rt.bench_all())
    _mgr_cache["t"] = now
    _mgr_cache["data"] = data
    return data


@router.get("/api/models/health-trend")
def models_health_trend(days: int = 7):
    """Model sağlık geçmişi — model başına başarı oranı + ort.
    gecikme (son `days` gün; set_health'in jsonl kaydından)."""
    from marjio.core.routing import health_trend  # noqa: PLC0415
    names = {getattr(m, "id", None): getattr(m, "name", None)
             for m in _srv.models.all()}
    items = health_trend(min(max(days, 1), 30))
    for it in items:
        it["name"] = names.get(it["model"]) or it["model"]
    return {"items": items, "days": days}


@router.get("/api/routing")
def get_routing():
    """Rol-bazlı model yönlendirme tablosu (kategori -> model id).

    `models` anahtarı her model için sağlık/latency/BFCL profil
    detayını döner — Modeller paneli zengin görünümü için (J1)."""
    from marjio.core.routing import routing, CATEGORIES
    detail = {}
    for m in _srv.models.all():
        mid = getattr(m, "id", None) or str(m)
        profs = {c: round(routing.profile_score(mid, c), 2)
                 for c in CATEGORIES}
        detail[mid] = {
            "health": (round(routing.get_health(mid), 2)
                       if routing.health_known(mid) else None),
            "latency_ms": routing.get_latency(mid),
            "profiles": {c: v for c, v in profs.items() if v > 0},
        }
    return {"routes": routing.get(), "categories": list(CATEGORIES),
            "models": detail}


class RoutingIn(BaseModel):
    category: str
    model_id: str = ""


@router.post("/api/routing")
def set_routing(body: RoutingIn):
    from marjio.core.routing import routing
    if not routing.set(body.category, body.model_id):
        raise HTTPException(400, f"Geçersiz kategori: {body.category}")
    _srv.journal.append("model",
                        f"Yönlendirme: {body.category} -> "
                        f"{body.model_id or '(otomatik)'}")
    return {"ok": True, "routes": routing.get()}

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
