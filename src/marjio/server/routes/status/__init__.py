"""Çekirdek endpoint'ler — status, persona, proaktif, codegraph,
self-improve, brief, gpu, politika modu/değerlendirme."""

from __future__ import annotations

import re
import subprocess
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException

from marjio import __version__ as APP_VERSION
from marjio.server.schemas import ActionIn, ModeIn  # noqa: F401 — şema tipleri

router = APIRouter()


# --- Durum / persona / proaktif -------------------------------------------------

# nvidia-smi raporu + boş VRAM her /api/status çağrısında ayrı süreç
# açıyordu (~200-500ms x2). Donanım değerleri saniyeler içinde anlamlı
# değişmez — 10sn TTL cache durum çubuğu/mod geçişini hızlandırır.
_HW_CACHE: dict = {"ts": 0.0, "hardware": None, "vram_free": None}
_HW_TTL = 10.0


def _hw_snapshot() -> tuple[dict, int | None]:
    now = time.time()
    if now - _HW_CACHE["ts"] > _HW_TTL:
        _HW_CACHE["hardware"] = _srv.HardwareProbe.report()
        _HW_CACHE["vram_free"] = getattr(
            _srv.llm, "_free_vram_mb", lambda: None)()
        _HW_CACHE["ts"] = now
    return _HW_CACHE["hardware"], _HW_CACHE["vram_free"]


# v2.2.9 — /api/status ~1.2sn sürüyordu: llm/ollama health probları
# kapalı portta timeout'un tamamını yakıyor (SYN düşmesi), media.status
# içinde nvidia-smi + comfyui probe var. UI bunu ~15sn'de bir soruyor;
# yavaş probe demetini 3sn cache'lemek tekrar çağrıları ~50ms'e indirir.
# Canlı alanlar (mode, active_model, pending sayıları) cache DIŞINDA.
_SLOW_CACHE: dict = {"ts": 0.0, "data": None}
_SLOW_TTL = 3.0


def _slow_probes() -> dict:
    now = time.time()
    if _SLOW_CACHE["data"] and now - _SLOW_CACHE["ts"] < _SLOW_TTL:
        return _SLOW_CACHE["data"]
    probe: dict = {}

    def _probe(name, fn):
        try:
            probe[name] = fn()
        except Exception:
            probe[name] = None

    t1 = threading.Thread(target=_probe, args=("llm", _srv.llm.status),
                          daemon=True)
    t2 = threading.Thread(target=_probe, args=("ollama", _srv.ollama.status),
                          daemon=True)
    t1.start(); t2.start()
    t1.join(timeout=8); t2.join(timeout=8)
    llm_st = probe.get("llm") or {"reachable": False, "running": False}
    oll_st = probe.get("ollama") or {"reachable": False,
                                   "installed": bool(_srv.ollama.exe)}
    lw = _srv._loadwatch.status()
    data = {
        "llm": llm_st,
        "ollama": oll_st,
        "media": _srv.media.status(),
        "resources": {
            "ram_free_mb": getattr(_srv.llm, "_free_ram_mb",
                                   lambda: None)(),
            "vram_free_mb": _hw_snapshot()[1],
            "llama_managed": llm_st.get("managed"),
            # Bizim başlatmadığımız llama-server'lar — RAM/VRAM yiyen
            # orphan süreçleri görünür kılar (tespit, öldürme yok)
            "foreign_llama": (_srv.llm.foreign_llama_servers()
                              if hasattr(_srv.llm, "foreign_llama_servers")
                              else []),
            "embed": _srv.embedder.status(),
            "embedded_msgs": _srv.archive.embedded_count(),
            "gpu": {"busy": _srv._loadwatch.is_busy(),
                    "util": lw.get("util"),
                    "temp_c": lw.get("temp_c")},
        },
    }
    _SLOW_CACHE["ts"] = now
    _SLOW_CACHE["data"] = data
    return data


@router.get("/api/status")
def status():
    active = _srv._active_model(prefer_chat=True)
    slow = _slow_probes()
    return {
        "name": "Marjio",
        "version": APP_VERSION,
        "mode": _srv.engine.mode.value,
        "llm": slow["llm"],
        "ollama": slow["ollama"],
        "media": slow["media"],
        "active_model": (active.name if active else None),
        "hardware": _hw_snapshot()[0],
        "resources": slow["resources"],
        "finance_block": "aktif — istisnasız",
    }


@router.get("/api/smoke")
def smoke():
    """Hızlı sağlık kontrolü — restart sonrası ilk isteğin öncesinde
    kritik servislerin ayakta olduğunu doğrular. Tüm kontroller
    ucuz/cache'li olmalı; ağır model yüklemesi ASLA tetiklenmez."""
    checks: dict[str, dict] = {}

    # 1) Politika + ayarlar deposu okunabilir mi
    try:
        mode = _srv.engine.mode.value
        n_settings = len(_srv.settings.all())
        checks["policy"] = {"ok": True,
                            "detail": f"mod={mode}, {n_settings} grup"}
    except Exception as e:  # noqa: BLE001
        checks["policy"] = {"ok": False, "detail": str(e)[:120]}

    # 2) Model ikilisi: binary var mı + aktif model çözümlenebiliyor mu
    try:
        st = _srv.llm.status()
        active = _srv._active_model(prefer_chat=True)
        checks["llm"] = {"ok": bool(st.get("binary_found")),
                         "detail": (f"binary={'var' if st.get('binary_found') else 'YOK'}"
                                    f" · aktif={active.name if active else 'yok'}"
                                    f" · reachable={st.get('reachable')}")}
    except Exception as e:  # noqa: BLE001
        checks["llm"] = {"ok": False, "detail": str(e)[:120]}

    # 3) Vektör hafıza (qdrant local) — koleksiyon erişilebilir mi
    try:
        from marjio.core import vectormem  # noqa: PLC0415
        ok = vectormem.available()
        pts = vectormem.count() if ok else 0
        checks["vectormem"] = {"ok": ok,
                               "detail": f"{pts} nokta"
                               if ok else vectormem.load_error()}
    except Exception as e:  # noqa: BLE001
        checks["vectormem"] = {"ok": False, "detail": str(e)[:120]}

    # 4) Embed sunucusu (opsiyonel — kapalıysa hashing moduna düşer,
    # hata değil)
    try:
        from marjio.core.embeddings import embedder  # noqa: PLC0415
        es = embedder.status()
        reach = es.get("reachable", False)
        if not reach:
            # embed sunucusu backend dışı süreçte çalışıyor olabilir —
            # /health'e doğrudan bak (2sn, ucuz)
            import urllib.request as _ur  # noqa: PLC0415
            try:
                with _ur.urlopen(
                        f"{embedder.base_url}/health", timeout=2) as r:
                    reach = r.status == 200
            except Exception:  # noqa: BLE001
                pass
        checks["embed"] = {"ok": es.get("available", False),
                           "detail": ("çalışıyor" if reach
                                      else "kapalı (hashing modu)")}
    except Exception as e:  # noqa: BLE001
        checks["embed"] = {"ok": False, "detail": str(e)[:120]}

    # 5) Sohbet arşivi yazılabilir mi (konuşma deposu)
    try:
        convs = _srv.conversations.list()
        checks["archive"] = {"ok": True,
                             "detail": f"{len(convs)} konuşma"}
    except Exception as e:  # noqa: BLE001
        checks["archive"] = {"ok": False, "detail": str(e)[:120]}

    ok_all = all(c["ok"] for k, c in checks.items()
                 if k != "embed")   # embed opsiyonel
    return {"ok": ok_all, "checks": checks,
            "ts": int(time.time())}


@router.get("/api/persona")
def get_persona(scope: str | None = None):
    """Marjio benlik + kullanıcı profili + öğrenilenler."""
    first_ts = None
    try:
        first = _srv.journal.tail(5000)
        if first:
            first_ts = first[0].get("ts")
    except Exception:
        pass
    marjio = _srv.persona.marjio_stats(
        uptime_seconds=time.time() - _srv._BOOT_TS,
        journal_first_ts=first_ts,
        test_stats=_srv._test_stats())
    marjio["loc"] = _srv._loc_count()
    marjio["loc_peak"] = _srv.persona.note_loc(marjio["loc"])
    marjio["name"] = "Marjio"
    try:
        from marjio import __version__ as _ver  # noqa: PLC0415
        marjio["version"] = _ver
    except Exception:
        pass
    try:
        _act = _srv._active_model(prefer_chat=True)
        if _act:
            # Shard soneki dostça gösterim için atılır:
            # "…-00001-of-00004" → "…"
            marjio["active_model"] = re.sub(
                r"-\d{5}-of-\d{5}$", "", str(_act.name))
    except Exception:
        pass
    learned = _srv.persona.entries(scope, limit=300)
    from marjio.core import userprofile as _up  # noqa: PLC0415
    return {"marjio": marjio,
            "user": _srv.persona.user_profile(),
            "userprofile": _up.status(),
            "learned": learned,
            "counts": {"marjio": len(_srv.persona.entries("marjio")),
                       "user": len(_srv.persona.entries("user")),
                       "world": len(_srv.persona.entries("world"))}}


@router.put("/api/persona/{entry_id}")
def persona_update(entry_id: str, body: dict):
    """Öğrenilen kaydın metnini düzeltir — yanlış 'hatırla' için
    sil+yeniden öğretmek yerine düzenleme."""
    e = _srv.persona.update(entry_id, str((body or {}).get("text", "")))
    if not e:
        raise HTTPException(404, "Kayıt bulunamadı veya metin boş")
    _srv.journal.append("system",
                        f"Persona kaydı düzeltildi: {entry_id}",
                        data={"domain": "profil"})
    return {"ok": True, "entry": e}


@router.delete("/api/persona/{entry_id}")
def persona_forget(entry_id: str):
    if not _srv.persona.forget(entry_id):
        raise HTTPException(404, "Kayıt bulunamadı")
    _srv.journal.append("system", f"Persona kaydı silindi: {entry_id}",
                        data={"domain": "profil"})
    return {"ok": True}


@router.get("/api/proactive")
def proactive_context():
    """Faz 17 — proaktif bağlam: takvim + hava + onay + checkpoint."""
    items = _srv._proactive_items()
    return {"lines": [i["text"] for i in items],
            "items": items, "count": len(items)}


@router.get("/api/suggestions")
def suggestions():
    """Öneri Motoru — sohbette tıklanabilir öneri çipleri.

    Öğeler {icon,text,prompt|action}: prompt sohbete mesaj gider,
    action UI tarafında çözülür (pending → bildirimler)."""
    return {"items": _srv._suggestions()}


@router.get("/api/conditions")
def conditions():
    """Koşul kuralları — güncel metrik değeri + tetik durumu +
    son ateşlenme. Canlı Durum panelindeki kontrol merkezi."""
    return _srv.conditions_status()


@router.get("/api/procedures")
def procedures_list(project_id: str | None = None, limit: int = 50):
    """Prosedürel bellek — başarılı ajan çalışması şablonları."""
    return {"items": _srv.procedures.list(project_id=project_id,
                                         limit=min(limit, 200))}


@router.delete("/api/procedures/{pid}")
def procedures_delete(pid: str):
    """Prosedürel bellek şablonunu siler."""
    if not _srv.procedures.delete(pid):
        raise HTTPException(404, "Prosedür yok")
    _srv.journal.append("system", f"Prosedür silindi: {pid[:40]}",
                        data={"domain": "profil"})
    return {"ok": True}


@router.get("/api/intent-graph")
def intent_graph_stats():
    """Niyet grafı — varlık/ilişki katmanı istatistik + güçlü kenarlar."""
    return {"stats": _srv.intent_graph.stats(),
            "edges": _srv.intent_graph.list_edges()}


@router.get("/api/approval-patterns")
def approval_patterns_stats():
    """PLAN-3.0 Faz 3 — öğrenen otonomi: onay örüntüsü istatistikleri."""
    from marjio.core import approval_patterns as _ap  # noqa: PLC0415
    return _ap.stats()


@router.get("/api/character")
def character_status():
    """Karakter ilerleme sistemi — seviye, XP, form, yetenekler."""
    from marjio.core import character as _ch  # noqa: PLC0415
    return _ch.status()


@router.get("/api/profile")
def profile_info():
    """Aktif ürün profili (core|business|pro) + gating özeti."""
    from marjio.core import profile as _prof  # noqa: PLC0415
    return _prof.info()


@router.post("/api/profile")
def profile_set(body: dict):
    """Profil değiştir (admin scope gerekir — _ADMIN_WRITE_PREFIXES)."""
    from marjio.core import profile as _prof  # noqa: PLC0415
    res = _prof.set_profile((body or {}).get("profile"))
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "Geçersiz profil")
    _srv.journal.append("system",
                        f"Ürün profili değiştirildi: {res['profile']}")
    return res


@router.get("/api/testwatch")
def testwatch_last(limit: int = 20):
    """PLAN-3.0 Faz 2.3 — otomatik test koşularının son durumları."""
    from marjio.core import testwatch as _tw  # noqa: PLC0415
    return {"runs": _tw.last_all(limit)}


@router.get("/api/trace-stats")
def trace_stats(limit_conv: int = 60):
    """PLAN-3.0 Faz 4 — karar izi istatistikleri.

    Son N konuşmadaki asistan mesajlarının meta.trace/health
    alanlarından rota/niyet/araç/sağlık dağılımı üretir. Amaç:
    hangi rotanın sağlıksız tur oranı yüksek görünsün — "zayıf rota"
    sinyali brifing/öneri katmanına beslenebilir.
    """
    convs = sorted(_srv.conversations.all_raw(),
                   key=lambda c: c.get("updated_at", 0),
                   reverse=True)[:max(1, min(limit_conv, 300))]
    routes: dict[str, int] = {}
    intents: dict[str, int] = {}
    tools: dict[str, int] = {}
    health = {"ok": 0, "warn": 0, "bad": 0}
    turns = 0
    with_trace = 0
    for c in convs:
        for m in c.get("messages") or []:
            if m.get("role") != "assistant":
                continue
            meta = m.get("meta") or {}
            tr = meta.get("trace") or {}
            if not tr and not meta.get("health"):
                continue
            turns += 1
            if tr:
                with_trace += 1
                r = str(tr.get("route") or "?")
                routes[r] = routes.get(r, 0) + 1
                it = tr.get("intent")
                if it:
                    intents[str(it)] = intents.get(str(it), 0) + 1
                for t in (tr.get("tools") or [])[:12]:
                    tools[str(t)] = tools.get(str(t), 0) + 1
            h = meta.get("health") or {}
            lvl = h.get("level")
            if lvl in health:
                health[lvl] += 1
    def _top(d: dict, n: int = 8):
        return sorted(d.items(), key=lambda kv: -kv[1])[:n]
    return {"turns": turns, "with_trace": with_trace,
            "routes": _top(routes), "intents": _top(intents, 6),
            "tools": _top(tools, 10), "health": health}


@router.get("/api/autonomy-log")
def autonomy_log(limit: int = 50, hours: float = 0):
    """PLAN-3.0 3.6 — otonomi günlüğü: sistemin kendi kararları.

    Otomatik onaylar, sağlık uyarıları, hata örüntüleri ve oturum/
    proje güveni geçişleri journal'dan süzülür — 'neyi otomatik
    yaptın' sorusunun cevabı."""
    since = time.time() - hours * 3600 if hours > 0 else None
    kinds = {"auto_approved", "health", "error_pattern", "autonomy"}
    out = []
    for e in reversed(_srv.journal.tail(20000, since=since)):
        if e.get("kind") in kinds:
            out.append(e)
            if len(out) >= min(limit, 500):
                break
    return {"entries": list(reversed(out)), "count": len(out)}


# --- Kod grafiği -----------------------------------------------------------------

@router.get("/api/codegraph")
def codegraph(path: str):
    """Python bağımlılık grafiği — kök altındaki .py import kenarları."""
    from marjio.core import codegraph as _cg
    p = Path(path).resolve()
    action = _srv.Action(type=_srv.ActionType.READ_LOCAL, path=str(p))
    d = _srv.engine.evaluate(action)
    if not d.allowed:
        _srv._journal_decision(action, d)
        raise HTTPException(403, d.reason)
    res = _cg.build(p)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "Grafik kurulamadı"))
    return res


# --- Self-improve / brifing / gpu -------------------------------------------------

@router.get("/api/self-improve")
def self_improve_history(limit: int = 5):
    """Kayıtlı self-improve önerilerinin geçmişi (journal'dan)."""
    out = []
    try:
        for e in reversed(_srv.journal.tail(5000)):
            if e.get("kind") != "system":
                continue
            if "self-improve" not in str(e.get("summary", "")).lower():
                continue
            sugs = (e.get("data") or {}).get("suggestions") or []
            out.append({"ts": e.get("ts", 0),
                        "when": time.strftime(
                            "%d.%m %H:%M",
                            time.localtime(e.get("ts", 0))),
                        "suggestions": [str(s) for s in sugs]})
            if len(out) >= limit:
                break
    except Exception:
        pass
    return {"items": out}


# --- Onarım kuyruğu -------------------------------------------------------------

@router.get("/api/repair-queue")
def repair_queue_list():
    from marjio.core.repair_queue import repair_queue as rq  # noqa: PLC0415
    return {"items": rq.list()}


@router.post("/api/repair-queue")
def repair_queue_add(body: dict):
    from marjio.core.repair_queue import repair_queue as rq  # noqa: PLC0415
    prompt = str((body or {}).get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(400, "prompt gerekli")
    item = rq.add(prompt, reason=str(
        (body or {}).get("reason") or ""))
    _srv.journal.append(
        "system", f"Onarım kuyruğuna eklendi: {prompt[:80]}",
        data={"queue_id": item["id"]})
    return {"ok": True, "item": item}


@router.delete("/api/repair-queue/{iid}")
def repair_queue_del(iid: str):
    from marjio.core.repair_queue import repair_queue as rq  # noqa: PLC0415
    if not rq.remove(iid):
        raise HTTPException(404, "Kuyruk öğesi yok")
    return {"ok": True}


_BRIEF_CACHE: dict = {"ts": 0.0, "reply": ""}
_BRIEF_TTL = 600  # sn — brifing hesabı journal taraması yapar, sık poll'e karşı


@router.get("/api/brief")
def brief():
    """Günlük brifing — açılışta proaktif banner için."""
    try:
        if time.time() - _BRIEF_CACHE["ts"] < _BRIEF_TTL \
                and _BRIEF_CACHE["reply"]:
            return {"reply": _BRIEF_CACHE["reply"],
                    "date": time.strftime("%Y-%m-%d"), "cached": True}
        reply = _srv._brief_reply().get("reply", "")
        _BRIEF_CACHE["ts"], _BRIEF_CACHE["reply"] = time.time(), reply
        return {"reply": reply, "date": time.strftime("%Y-%m-%d")}
    except Exception as e:
        return {"reply": "", "date": time.strftime("%Y-%m-%d"),
                "error": str(e)}


@router.get("/api/weekly-report")
def weekly_report():
    """Satışa dönük haftalık özet — `/hafta` ile aynı üretici."""
    try:
        res = _srv._weekly_report()
        return {"reply": res.get("reply", ""),
                "markdown": res.get("reply", "")}
    except Exception as e:
        raise HTTPException(500, f"Haftalık özet üretilemedi: {e}")


@router.get("/api/gpu/stats")
def gpu_stats():
    """Canlı GPU istatistiği — nvidia-smi ile (varsa).

    S21/F6 — `/api/gpu` system router'ında tek çıkış noktasıdır;
    çakışan ikinci kayıt bu ayrı yola taşındı.
    """
    try:
        out = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        ).stdout.strip()
        u, mu, mt, t = [x.strip() for x in out.split(",")]
        return {"ok": True, "util_pct": int(u), "mem_used_mb": int(mu),
                "mem_total_mb": int(mt), "temp_c": int(t)}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


# --- Kullanıcı profili ---------------------------------------------------------

@router.get("/api/userprofile")
def userprofile_status():
    """Sohbetlerden öğrenilen kullanıcı profili özeti + modele giden
    bağlam metni."""
    from marjio.core import userprofile  # noqa: PLC0415
    return {**userprofile.status(),
            "context": userprofile.profile_context()}


@router.post("/api/userprofile/reset")
def userprofile_reset():
    from marjio.core import userprofile  # noqa: PLC0415
    userprofile.reset()
    _srv.journal.append("system", "Kullanıcı profili sıfırlandı",
                        data={"domain": "profil"})
    return {"ok": True}


# --- Politika ---------------------------------------------------------------------

@router.get("/api/policy/mode")
def get_mode():
    return {"mode": _srv.engine.mode.value}


@router.post("/api/policy/mode")
def set_mode(body: ModeIn):
    try:
        m = _srv._mode_enum(body.mode)
    except ValueError:
        raise HTTPException(400, f"Geçersiz mod: {body.mode}")
    _srv.engine.set_mode(m)
    # kalıcılaştır — aksi halde yeniden başlatmada varsayılana döner
    _srv.settings.update("policy", {"mode": m.value})
    if body.project_id:
        _srv.workspaces.set_mode(body.project_id, m.value)
    _srv.journal.append("system", f"Yetki modu değiştirildi: {m.value}",
                        data={"mode": m.value, "project_id": body.project_id})
    return {"mode": m.value}


@router.post("/api/policy/evaluate")
def evaluate(body: ActionIn):
    try:
        atype = _srv.ActionType(body.type)
    except ValueError:
        raise HTTPException(400, f"Geçersiz eylem türü: {body.type}")
    action = _srv.Action(type=atype, path=body.path, url=body.url,
                         command=body.command, detail=body.detail,
                         approved=body.approved)
    decision = _srv.engine.evaluate(action)
    _srv._journal_decision(action, decision)
    return decision.to_dict()

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
