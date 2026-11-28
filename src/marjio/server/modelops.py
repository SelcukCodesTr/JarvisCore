"""Model/politika yardımcıları — app.py'den çıkarıldı (v2.2.5).

 Aktif model çözümü, argüman üretimi (KV/offload/vision), model
 değiştirme, zamansal hatırlama, proaktif bağlam, checkpoint,
 TTS/STT ses ayarları, autostart, ayar uygulama, ComfyUI startup,
 envanter ve ollama adlandırma burada yaşar. app store'larına
 AppObjectProxy ile geç bağlanılır — import döngüsü yok, test
 monkeypatch'leri `srv.*` üzerinden çalışmaya devam eder.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

from marjio.core.models import HardwareProbe, LlamaCppServer
from marjio.policy.model import Action, ActionType
from marjio.server._app_proxy import bind

bind([
    "app", "agentruns", "conversations", "embedder", "engine", "journal",
    "llm", "media", "models", "ollama", "reminders", "settings",
    "_mode_enum", "_pending_tools", "_weather_now", "ACTIVE_MODEL_FILE",
    "DATA", "MODEL_ROOTS", "SCHEMA_GROUPS",
], globals())


def _journal_decision(action: Action, decision) -> None:
    journal.append("policy_decision", action.describe(), data={
        "action": action.type.value, "target": action.path or action.url or action.command,
        "decision": decision.to_dict(),
    })

def _get_active_id() -> str | None:
    try:
        return json.loads(ACTIVE_MODEL_FILE.read_text(encoding="utf-8")
                          ).get("model_id")
    except Exception:
        return None

def _set_active_id(model_id: str | None) -> None:
    if model_id is None:
        ACTIVE_MODEL_FILE.unlink(missing_ok=True)
        return
    ACTIVE_MODEL_FILE.write_text(json.dumps({"model_id": model_id}),
                                 encoding="utf-8")

def _find_model(query: str):
    """Serbest metin sorgusunu envanter kaydına eşler (id/ad/dosya adı).

    Karşılaştırma alfanümerik-normalize: 'qwen 3 14b' ≈ 'qwen3-14b'.
    """
    import re as _re
    from marjio.core.orchestrator import _fold
    q = _re.sub(r"[^a-z0-9]", "", _fold(query.strip()))
    if not q:
        return None
    best = None
    for rec in models.all():
        cands = {_fold(rec.id), _fold(rec.name),
                 _fold(Path(rec.path).stem if rec.path else "")}
        for c in cands:
            ca = _re.sub(r"[^a-z0-9]", "", c)
            if not ca:
                continue
            if q == ca or q in ca or (len(ca) >= 3 and ca in q):
                score = (2 if q == ca else 1) + (1 if rec.enabled else 0)
                if best is None or score > best[0]:
                    best = (score, rec)
    if best is None:
        # Rakam-duyarsız tur — "qwen coder 30b" ≈ "qwen3-coder-30b".
        # Önce tam eşitlik, sonra ≥6 karakterlik içerme (çakışma riskini
        # azaltmak için kısa adaylar elenir).
        q2 = _re.sub(r"\d", "", q)
        if len(q2) >= 4:
            for rec in models.all():
                cands = {_fold(rec.id), _fold(rec.name),
                         _fold(Path(rec.path).stem if rec.path else "")}
                for c in cands:
                    ca2 = _re.sub(r"\d", "",
                                  _re.sub(r"[^a-z0-9]", "", c))
                    if not ca2:
                        continue
                    hit = (q2 == ca2
                           or (len(ca2) >= 6 and ca2 in q2)
                           or (len(q2) >= 6 and q2 in ca2))
                    if hit:
                        score = (2 if q2 == ca2 else 1) \
                            + (1 if rec.enabled else 0)
                        if best is None or score > best[0]:
                            best = (score, rec)
    return best[1] if best else None

def _active_model(prefer_chat: bool = False, model_id: str | None = None):
    """Etkinleştirilmiş modeli döndürür (ModelRecord|None).

    Öncelik: 1) açık istek (model_id) 2) kalıcı seçili model
    (active_model.json — kullanıcı `/model` ile belirledi) 3) profil
    seçimli ilk uygun model. 'derin' profiller günlük sohbette atlanır.
    """
    mid = model_id or _get_active_id()
    if mid:
        rec = models.get(mid)
        if rec is not None and rec.enabled:
            if rec.backend == "gguf" and not Path(rec.path).exists():
                pass   # dosya silinmiş — pasif; fallback'e düş
            else:
                return rec
    enabled = models.all(enabled_only=True)
    # Dosyası silinmiş kayıtlar envanterde 'pasif' kalır ama aktif
    # model seçimine girmesin — yoksa ilk mesajda patlar.
    gguf = [r for r in enabled
            if r.backend == "gguf" and r.path.lower().endswith(".gguf")
            and Path(r.path).exists()]
    if prefer_chat and gguf:
        light = [r for r in gguf if r.profile != "derin"]
        if light:
            gguf = light
    if gguf:
        return gguf[0]
    for rec in enabled:
        if rec.backend == "ollama" and rec.runtime_ref.startswith("ollama://"):
            return rec
    return None

def _vision_args(model_path: str) -> list[str]:
    """Modelin yanında mmproj*.gguf varsa --mmproj argümanını döndürür.

    Qwen3-VL / Gemma-3 gibi multimodal GGUF'lerde projector dosyası
    ayrıdır. Aynı klasörde birden çok mmproj olabilir (örn. gemma +
    qwen); model dosya adıyla en çok token paylaşanı seçilir.
    """
    import re as _re
    d = Path(model_path).parent

    def _norm(s: str) -> str:
        return _re.sub(r"[^a-z0-9]", "", s.lower())

    model_norm = _norm(Path(model_path).stem)
    best, best_score = None, 0
    try:
        for p in sorted(d.glob("*.gguf")):
            if not p.name.lower().startswith("mmproj") or not p.is_file():
                continue
            toks = [t for t in _re.findall(r"[a-z0-9]+", p.stem.lower())
                    if t != "mmproj" and len(t) >= 3]
            score = sum(1 for t in toks if t in model_norm)
            if score > best_score:
                best, best_score = p, score
    except OSError:
        pass
    return ["--mmproj", str(best)] if best else []

def _model_fit_warning(rec) -> str | None:
    """Model dosyası RAM+VRAM'e sığmıyorsa uyarı metni; yoksa None."""
    # mmap overcommit açıkken dosya boyutu resident RAM gerektirmez —
    # llama-server sayfalayarak çalıştırır; asıl denetim _preflight'te
    # (KV + çalışma seti) yapılır.
    if settings.get("models", "allow_overcommit", False):
        return None
    size = getattr(rec, "size_bytes", 0) or 0
    if not size:
        return None
    hw = HardwareProbe.report()
    vram = (hw.get("gpu") or {}).get("vram_gb") or 0
    usable = ((hw.get("ram_gb") or 0) + vram) * 0.8 * 1e9
    if size > usable:
        return (f"Bu model ~{size / 1e9:.0f} GB — sistemin kullanılabilir "
                f"belleği (RAM {hw.get('ram_gb')} GB + VRAM {vram} GB, "
                f"~%80'i) yetmez. Yükleme başarısız olur veya sistemi "
                f"boğar. Daha küçük bir quant/model seçin.")
    return None

def _kv_args() -> list[str]:
    """KV cache quantization argümanları (ayar: models.kv_cache_quant)."""
    q = str(settings.get("models", "kv_cache_quant", "f16"))
    if q in ("q8_0", "q4_0", "q4_1", "iq4_nl"):
        return ["--cache-type-k", q, "--cache-type-v", q]
    return []

def _offload_args(model_path: str) -> list[str]:
    """VRAM offload politikası (ayar: models.gpu_offload).

    auto: model VRAM'in ~%80'ine sığmıyorsa ve MoE ise uzman
    ağırlıklarını CPU'ya al (--cpu-moe) — dikkat/embedding GPU'da
    kalır, VRAM dramatik rahatlar, hız kaybı sınırlı.
    all: her zaman -ngl ile (ayar). cpu_moe: MoE'de her zaman CPU.
    """
    mode = str(settings.get("models", "gpu_offload", "auto"))
    if mode == "all":
        return []
    try:
        moe = LlamaCppServer._gguf_is_moe(str(model_path))
    except Exception:
        moe = False
    if not moe:
        return []
    if mode == "cpu_moe":
        return ["--cpu-moe"]
    # auto — yalnızca VRAM'e sığmayacaksa devreye gir
    size = LlamaCppServer._gguf_size_bytes(str(model_path))
    free = getattr(llm, "_free_vram_mb", lambda: None)()
    if free is not None and size / 1e6 > free * 0.8:
        return ["--cpu-moe"]
    return []

def _load_args(model_path: str,
               ctx_override: int | None = None) -> dict:
    """Modeli yüklemek için (ngl, extra_args) demeti — Model Yöneticisi.

    models.auto_offload açıksa plan_model'in kararını kullanır:
    sığarsa -ngl -1, MoE ise --cpu-moe, dense ise hesaplanan katman
    sayısı. Kapalıysa kullanıcının n_gpu_layers ayarı + eski
    gpu_offload modu geçerli olur.

    ctx_override: model kaydındaki ctx_size (>0) global ayarın
    yerine geçer — KV'si şişkin mimariler (Inkling) için.
    """
    from marjio.core.model_manager import plan_model
    ctx = int(ctx_override or settings.get("models", "ctx_size", 8192))
    vision = _vision_args(model_path)
    kv = _kv_args()
    if not settings.get("models", "auto_offload", True):
        return {"n_gpu_layers": int(settings.get("models",
                                                 "n_gpu_layers", -1)),
                "ctx_size": ctx,
                "extra_args": kv + _offload_args(model_path) + vision}
    mode = str(settings.get("models", "gpu_offload", "auto"))
    if mode == "all":
        return {"n_gpu_layers": -1, "ctx_size": ctx,
                "extra_args": kv + vision}
    if mode == "cpu_moe":
        moe = LlamaCppServer._gguf_is_moe(str(model_path))
        return {"n_gpu_layers": -1, "ctx_size": ctx,
                "extra_args": kv + (["--cpu-moe"] if moe else []) + vision}
    plan = plan_model(model_path, ctx_size=ctx)
    ngl = plan.get("ngl")
    off = ["--cpu-moe"] if plan.get("cpu_moe") else []
    return {"n_gpu_layers": (-1 if ngl is None else int(ngl)),
            "ctx_size": ctx,
            "extra_args": kv + off + vision, "plan": plan}

def _ctx_fit_warning(rec, ctx_size: int) -> str | None:
    """Bağlam boyutu KV cache'i boş RAM'e sığmıyorsa uyarı metni."""
    try:
        kv = LlamaCppServer._gguf_kv_bytes(str(rec.path), ctx_size)
    except Exception:
        return None
    free = LlamaCppServer._free_ram_mb()
    if free and kv / 1e6 > free * 0.9:
        return (f"ctx={ctx_size} için tahmini KV ~{kv / 1e9:.1f} GB — "
                f"boş RAM {free / 1024:.1f} GB; büyük ihtimalle yetmez. "
                f"Daha düşük ctx seçin veya KV quantization "
                f"(q8_0) açın.")
    return None

def _switch_model(query: str) -> dict:
    """Modeli aktif seçer: etkinleştirir + active_model.json'a yazar.

    query == "__next__" ("başka model" doğal dil isteği): aktif
    olmayan en hafif GGUF modelini seçer — büyük modelin bellek
    hatası sonrası kullanıcının "başka bir şeyle cevap ver" demesi
    için deterministik kaçış yolu.
    """
    query = (query or "").strip()
    via_next = query == "__next__"
    if via_next:
        active = _get_active_id()
        pool = [r for r in models.all(enabled_only=True)
                if r.id != active and r.backend == "gguf"
                and str(r.path).lower().endswith(".gguf")]
        if not pool:
            return {"reply": "Aktif model dışında etkin GGUF model "
                    "yok — `/modeller` ile envanteri görün.",
                    "backend": "orchestrator"}
        pool.sort(key=lambda r: (r.size_bytes or 0))
        rec = pool[0]
    else:
        if not query:
            return {"reply": "Hangi model? `/modeller` ile listeleyebilirsiniz.",
                    "backend": "orchestrator"}
        rec = _find_model(query)
        if rec is None:
            return {"reply": f"'{query}' ile eşleşen model bulunamadı. "
                    "`/modeller` ile envanteri görün.", "backend": "orchestrator"}
    action = Action(type=ActionType.MODEL_MANAGE,
                    detail=f"activate {rec.id}", approved=True)
    decision = engine.evaluate(action)
    if not decision.allowed:
        _journal_decision(action, decision)
        return {"reply": f"Politika reddetti: {decision.reason}",
                "backend": "orchestrator"}
    if not rec.enabled:
        models.set_enabled(rec.id, True)
    _set_active_id(rec.id)
    journal.append("model", f"Aktif model değiştirildi: {rec.name}",
                   data={"model_id": rec.id, "profile": rec.profile,
                         "backend": rec.backend})
    warn = _model_fit_warning(rec)
    warn_txt = f"\n\n⚠ {warn}" if warn else ""
    prefix = ("Başka model istedin — en hafif uygun model seçildi: "
              if via_next else "")
    return {"reply": (prefix + f"✅ Aktif model: **{rec.name}** "
                      f"(profil: {rec.profile}, backend: {rec.backend})\n"
                      "Sohbet bu modelle devam edecek; ilk mesajda "
                      "belleğe yüklenecek (~birkaç dakika sürebilir)."
                      + warn_txt),
            "backend": "orchestrator", "model_id": rec.id}

_RECALL_TRIGGERS = re.compile(
    r"(?i)(ne\s+yapt|neler\s+oldu|ne\s+oldu|yap[ıi]ld[ıi]|"
    r"değiştir|degistir|"
    r"olanlar|özet|ozet|aktivite|"
    r"durum|gelişme|gelisme|haber|neler\s+yapt|kayıt|kayit)")

def _temporal_recall(message: str) -> dict | None:
    """'dün ne yaptın?', 'bu hafta neler oldu?' gibi zamansal
    soruları journal'dan model çağırmadan cevaplar."""
    low = message.lower()
    if not _RECALL_TRIGGERS.search(low):
        return None
    now = time.time()
    day_start = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    # windows: (start_ts, end_ts, label)
    windows = [
        (day_start, now, "bugün"),
        (day_start - 86400, day_start, "dün"),
        (now - 7 * 86400, now, "son 7 gün"),
        (now - 14 * 86400, now - 7 * 86400, "geçen hafta"),
        (now - 30 * 86400, now, "son 30 gün"),
        (now - 60 * 86400, now - 30 * 86400, "geçen ay"),
    ]
    # hangi pencere(ler)?
    picked = []
    if re.search(r"(?i)\bbug[uü]n\b|\bbu\s+gun\b", low):
        picked.append(windows[0])
    if re.search(r"(?i)\bd[uü]n\b", low):
        picked.append(windows[1])
    if re.search(r"(?i)ge[cç]en\s+hafta", low):
        picked.append(windows[3])
    if re.search(r"(?i)bu\s+hafta", low):
        picked.append(windows[2])
    if re.search(r"(?i)ge[cç]en\s+ay", low):
        picked.append(windows[5])
    if re.search(r"(?i)bu\s+ay", low):
        picked.append(windows[4])
    if not picked:
        return None

    entries = journal.tail(50000)
    lines = []
    for start, end, label in picked:
        ev = [e for e in entries
              if start <= e.get("ts", 0) <= end]
        chats = sum(1 for e in ev if e.get("kind") == "chat")
        changes = sum(1 for e in ev if e.get("kind") == "file_change")
        decisions = sum(1 for e in ev if e.get("kind") == "policy_decision")
        media = sum(1 for e in ev if e.get("kind") == "media")
        models_ev = sum(1 for e in ev if e.get("kind") == "model")
        reminders = sum(1 for e in ev if e.get("kind") == "reminder")
        lines.append(f"## {label.capitalize()} — kayıtlar")
        lines.append("")
        lines.append(f"- 💬 Sohbet: **{chats}** · 📝 Dosya: **{changes}**"
                     f" · 🛡 Karar: **{decisions}** · 🎬 Medya: **{media}**"
                     + (f" · 🤖 Model: {models_ev}" if models_ev else "")
                     + (f" · ⏰ Hatırlatma: {reminders}"
                        if reminders else ""))
        recent = [e for e in ev if e.get("summary")][-10:]
        if recent:
            lines.append("")
            lines.append("**Son işlemler:**")
            for e in recent:
                when = time.strftime("%H:%M" if label in ("bugün", "dün")
                                     else "%d.%m %H:%M",
                                     time.localtime(e["ts"]))
                lines.append(f"- `{when}` {e['summary'][:110]}")
        lines.append("")
    journal.append("system", f"Zamansal hatırlama: {message[:80]}")
    return {"reply": "\n".join(lines).strip(),
            "backend": "orchestrator"}

def _proactive_items() -> list[dict]:
    """Yapılandırılmış proaktif satırlar — UI aksiyonları için
    'action' alanı taşır (brief/pending/resume)."""
    items: list[dict] = []
    today = date.today()
    # 1) Takvim: bugünkü program
    try:
        prog = []
        for r in reminders.list(enabled_only=True):
            try:
                nf = reminders.next_fire(r)
            except Exception:
                nf = None
            if nf and nf.date() == today:
                label = ((r.get("schedule") or {}).get("label")
                         or r.get("text", ""))[:60]
                prog.append(f"{nf.strftime('%H:%M')} {label}")
        if prog:
            items.append({"text": "📅 Bugünkü program: "
                                   + "; ".join(prog[:8]),
                          "action": "brief"})
    except Exception:
        pass
    # 2) Özel gün
    try:
        sp = [e["name"] for e in reminders.special_days(today.year)
              if e.get("date") == today]
        if sp:
            items.append({"text": "🎌 Bugün özel gün: "
                                   + ", ".join(sp),
                          "action": "brief"})
    except Exception:
        pass
    # 3) Hava (şehir ayarlıysa)
    try:
        w = _weather_now()
        if w and not w.startswith("("):
            # "Hava:" öneki şart — brifing kartı /hava/i ile eşliyor,
            # çıplak "🌦 🌡15°C" metni hücreyi boş bırakıyordu.
            items.append({"text": "🌦 Hava: " + w[:120],
                          "action": "brief"})
    except Exception:
        pass
    # 4) Bekleyen onaylar
    try:
        n = len(_pending_tools)
        if n:
            items.append({"text": f"🛡 {n} işlem onayınızı bekliyor "
                                  "— `/onay` veya `/reddet`",
                          "action": "pending"})
    except Exception:
        pass
    # 5) Yarım kalan checkpoint görevleri
    tasks = _unfinished_checkpoints(4)
    if tasks:
        items.append({"text": "⏸ Yarım kalan görevler: "
                              + " · ".join(tasks)
                              + " — 'devam et' ile sürdürülebilir",
                      "action": "resume"})
    return items

# ---------- Öneri Motoru (v1) -----------------------------------------------
# Durum sinyallerinden tıklanabilir öneriler üretir — "seni önceleyen
# asistan" vizyonunun ilk katmanı. Öğeler:
#   {icon, text, prompt}  → prompt sohbete mesaj olarak gider
#   {icon, text, action}  → action UI'da panel/aksiyon çalıştırır
# Saf tahmin değil, hatırlatma+öneri: sadece elimizdeki gerçek
# sinyaller (onay, yarım iş, rutin, gün/saat) kullanılır.

_SUGGEST_TTL = 60.0
_suggest_cache: dict[str, Any] = {"t": 0.0, "items": []}

_DAYS_TR = ["Pazartesi", "Salı", "Çarşamba", "Perşembe",
            "Cuma", "Cumartesi", "Pazar"]


def _today_routine(top: int = 2, min_count: int = 3) -> list[str]:
    """Bugünün hafta-günü rutin anahtar kelimeleri (varsa)."""
    try:
        from marjio.core import userprofile
        slot = (userprofile._load().get("dow_kw") or {}).get(
            str(date.today().weekday())) or {}
        return [w for w, c in sorted(slot.items(),
                                     key=lambda kv: -kv[1])
                if int(c or 0) >= min_count][:top]
    except Exception:
        return []


def _tool_health(top: int = 1) -> list[tuple[str, int, int]]:
    """Ajan Meta-Öğrenme v1 — son agent run'larındaki araç çıktılarında
    hata-örüntüsü taraması. Döner: [(araç, hata_sayısı, toplam), ...]
    Yalnızca hata oranı >=%50 ve >=3 hata olan araçlar."""
    try:
        runs = agentruns.runs.list(limit=30)
    except Exception:
        return []
    stats: dict[str, list[int]] = {}
    for r in runs:
        for s in (r.get("progress") or []):
            tool = str(s.get("tool") or "")
            if not tool:
                continue
            out = str(s.get("out") or "").lower()
            bad = any(k in out for k in (
                "hata", "error", "başarısız", "failed", "exception",
                "traceback", "reddedildi", "izin yok"))
            st = stats.setdefault(tool, [0, 0])
            st[1] += 1
            if bad:
                st[0] += 1
    out = [(t, e, n) for t, (e, n) in stats.items()
           if e >= 3 and n >= 4 and e / n >= 0.5]
    return sorted(out, key=lambda x: -x[1])[:top]


def _suggestions() -> list[dict]:
    """Öneri listesi — en fazla 5 öğe, öncelik sırasıyla."""
    now = time.time()
    if now - _suggest_cache["t"] < _SUGGEST_TTL:
        return _suggest_cache["items"]
    items: list[dict] = []
    today = date.today()

    # 1) Bekleyen onaylar — tıklama onaylamaz, bildirimlere götürür
    try:
        n = len(_pending_tools)
        if n:
            items.append({"icon": "🛡",
                          "text": f"{n} onay bekliyor",
                          "action": "pending"})
    except Exception:
        pass

    # 1b) Meta-öğrenme — sık hata veren araç varsa görünür uyarı
    try:
        bad = _tool_health(1)
        if bad:
            t, errs, total = bad[0]
            items.append({"icon": "🩺",
                          "text": f"{t} son {total} çağrıda {errs} hata",
                          "prompt": f"{t} aracı neden sık hata veriyor? "
                                    "son hataları incele"})
    except Exception:
        pass

    # 2) Yarım kalan iş — "devam edelim" doğal mesajı yeterli
    try:
        tasks = _unfinished_checkpoints(1)
        if tasks:
            items.append({"icon": "⏸",
                          "text": f"Yarım: {tasks[0][:46]}",
                          "prompt": "yarım kalan işe devam edelim"})
    except Exception:
        pass

    # 3) Bugünün rutini — profil öğrenmişse
    rpts = _today_routine()
    if rpts:
        items.append({"icon": "🔁",
                      "text": f"{_DAYS_TR[today.weekday()]} rutinin: "
                              + ", ".join(rpts),
                      "prompt": f"{rpts[0]} ile ilgili bugün "
                                "nerede kaldık?"})

    # 4) Gün/saat bazlı
    if today.weekday() == 0:
        items.append({"icon": "📊", "text": "Haftalık rapor",
                      "prompt": "/ozet"})
    elif today.weekday() >= 5:
        items.append({"icon": "🎉", "text": "Hafta sonu — "
                                  "proje dışı bir şey yapalım mı?",
                      "prompt": "bugün için eğlenceli bir önerin var mı?"})
    if time.localtime().tm_hour >= 21:
        items.append({"icon": "🌙", "text": "Gün kapanışı",
                      "prompt": "bugün yarım kalan iş var mı?"})

    items = items[:5]
    _suggest_cache["t"], _suggest_cache["items"] = now, items
    return items


def _proactive_context() -> list[str]:
    """Faz 17 — tek taramada toplanan proaktif bağlam satırları.

    Takvim (bugünkü program + özel gün) + hava + bekleyen onaylar +
    yarım kalan checkpoint görevleri. Brifing ve /api/proactive
    tarafından kullanılır; tüm kaynaklar bağımsız try/except'te.
    """
    return [i["text"] for i in _proactive_items()]

def _unfinished_checkpoints(limit: int = 4) -> list[str]:
    """Konuşma arşivindeki checkpoint meta'larından yarım görevleri
    toplar (yeniden eskiye, tekil)."""
    tasks: list[str] = []
    seen: set[str] = set()
    try:
        for c in reversed(conversations.all_raw()):
            for m in reversed((c.get("messages") or [])[-30:]):
                ck = (m.get("meta") or {}).get("checkpoint")
                if ck:
                    if isinstance(ck, dict):
                        t = str(ck.get("task") or "")[:80]
                        pj = ck.get("project")
                        if pj:
                            t = f"{t} [{pj}]"
                    else:
                        t = str(ck)[:80]
                    if t and t not in seen:
                        seen.add(t)
                        tasks.append(t)
                    break
            if len(tasks) >= limit:
                break
    except Exception:
        pass
    return tasks

def _tts_voice() -> str | None:
    return settings.get("media", "tts_voice") or None

def _stt_lang() -> str | None:
    v = settings.get("media", "stt_language", "auto")
    return None if v in (None, "", "auto") else v

_APPROVAL_KEYS = {
    "require_approval_run_command": ActionType.RUN_COMMAND,
    "require_approval_write": ActionType.WRITE_LOCAL,
    "require_approval_fetch": ActionType.NETWORK_READ,
    "require_approval_delete": ActionType.DELETE_LOCAL,
    "require_approval_social": ActionType.SOCIAL_POST,
}

def _set_autostart(enabled: bool) -> None:
    """Windows açılışında başlatma — HKCU Run anahtarı."""
    try:
        import winreg
        key_path = (r"Software\Microsoft\Windows\CurrentVersion\Run")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0,
                            winreg.KEY_SET_VALUE) as k:
            if enabled:
                cmd = (f'"{sys.executable}" -m uvicorn '
                       f'marjio.server.app:app --host 127.0.0.1 '
                       f'--port 8765')
                winreg.SetValueEx(k, "Marjio", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, "Marjio")
                except FileNotFoundError:
                    pass
    except Exception as e:
        journal.append("system", f"Autostart ayarı başarısız: {e}")

def _apply_settings(group: str, applied: dict) -> list[str]:
    """Değişen ayarları canlı bileşenlere uygular; restart notları döner."""
    notes: list[str] = []
    if group == "models":
        if "idle_unload_seconds" in applied:
            llm.idle_unload_seconds = int(applied["idle_unload_seconds"])
        if "embed_ngl" in applied:
            try:
                embedder.configure(ngl=int(applied["embed_ngl"]))
                notes.append("embed_ngl: bir sonraki embed çağrısında "
                             "geçerli (sunucu yeniden başlar)")
            except Exception as e:
                notes.append(f"embed_ngl uygulanamadı: {e}")
        for k in ("ctx_size", "n_gpu_layers", "auto_load_on_start"):
            if k in applied:
                notes.append(f"{k}: sonraki model yüklemesinde geçerli")
    elif group == "media":
        mv = settings.all().get("media", {})
        media.defaults = {k: mv.get(k) for k in
                          ("video_frames", "video_steps", "video_height",
                           "video_width", "video_guidance")}
        media.vram_min_mb = int(mv.get("vram_min_mb", 9216))
        media.ram_min_mb = int(mv.get("ram_min_mb", 12288))
        media.comfyui_configure(
            autostart=mv.get("comfyui_autostart", True),
            url=mv.get("comfyui_url"),
            port=mv.get("comfyui_port", 8188),
            extra_args=mv.get("comfyui_extra_args", ""))
    elif group == "policy":
        if "mode" in applied:
            try:
                engine.set_mode(_mode_enum(str(applied["mode"])))
            except ValueError:
                notes.append("Geçersiz mod değeri yok sayıldı")
        # Yalnızca kullanıcı gerçekten ayarladıysa override uygula —
        # varsayılanlar mevcut politika davranışını değiştirmesin.
        stored = settings.stored("policy")
        ov = {t: bool(stored[k]) for k, t in _APPROVAL_KEYS.items()
              if k in stored}
        # social_autonomy=otomatik → SOCIAL_POST onayı atlanır; ama
        # require_approval_social açıkça ayarlandıysa o kazanır.
        if (str(stored.get("social_autonomy") or "") == "otomatik"
                and ActionType.SOCIAL_POST not in ov):
            ov[ActionType.SOCIAL_POST] = False
        engine.set_approval_overrides(ov)
        from marjio.policy import locations
        locations.set_extra_protected(
            settings.get("policy", "critical_dirs", []) or [])
    elif group == "system":
        if "autostart" in applied:
            _set_autostart(bool(applied["autostart"]))
    elif group == "paths":
        notes.append("Yol değişiklikleri yeniden başlatmada geçerli")
    return notes

def _apply_all_settings() -> None:
    """Açılışta kayıtlı ayarları bileşenlere uygular."""
    for grp in SCHEMA_GROUPS:
        _apply_settings(grp, settings.all().get(grp, {}))

_COMFY_STARTUP_DONE = False

def startup_comfyui(*, background: bool = True) -> bool:
    """Tek seferlik ComfyUI başlatma kısayolu (gerçek sunucu girişi).

    Süreç başına yalnızca bir kez çalışır; import sırasında çağrılmaz.
    FastAPI startup olayı bunu kullanır. pytest altında veya
    MARJIO_SKIP_COMFY_START=1 iken hiçbir alt süreç oluşturmaz.
    """
    global _COMFY_STARTUP_DONE
    if _COMFY_STARTUP_DONE:
        return False
    _COMFY_STARTUP_DONE = True
    if (os.environ.get("MARJIO_SKIP_COMFY_START") == "1"
            or "pytest" in sys.modules):
        return False

    def _go() -> None:
        try:
            media.comfyui_ensure_started()
        except Exception as e:  # noqa: BLE001 — açılış engellenmemeli
            journal.append("system", f"ComfyUI otomatik başlatma hatası: {e}")

    if background:
        from marjio.core import jobs
        jobs.start("comfyui-autostart", "ComfyUI otomatik başlatma", _go)
    else:
        _go()
    return True

@app.on_event("startup")
def _on_startup_comfyui() -> None:
    """Uvicorn/desktop gerçek açılışında ComfyUI'yi hazırla (non-blocking)."""
    startup_comfyui()

def _list_models_reply() -> dict:
    rows = []
    for r in models.all():
        gb = f"{r.size_bytes/1e9:.1f} GB" if r.size_bytes else "?"
        flag = "✅" if _get_active_id() == r.id else ("●" if r.enabled else "○")
        rows.append(f"{flag} `{r.id}` — {r.name} · {r.profile} · "
                    f"{r.backend} · {gb}")
    scanned = models.scan_roots(MODEL_ROOTS)
    for s in scanned:
        if not any(r.path == s.path for r in models.all()):
            gb = f"{s.size_bytes/1e9:.1f} GB" if s.size_bytes else "?"
            rows.append(f"◇ `{s.id}` — {s.name} · tarandı · {gb}")
    body = "\n".join(rows) if rows else "(envanter boş)"
    return {"reply": f"**Model envanteri**\n\n{body}\n\n"
            "Aktif seçmek için: `/model <ad>` veya 'aktif modeli X yap'",
            "backend": "orchestrator"}

def _ollama_model_name(rec) -> str:
    return rec.runtime_ref[len("ollama://"):]
