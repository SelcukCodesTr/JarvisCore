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
    "_chat_impl", "_persist_chat", "ChatIn",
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
        # Takma ad: birebir eşleşme her şeyi ezer — kullanıcının
        # koyduğu isim belirsizliğe yer bırakmaz. Yalnızca tam eşleşme
        # veya kısa ekli başlangıç kabul edilir ("kodcuyu" gibi Türkçe
        # ekler); cümlenin ORTASINDA geçen alias eşleşmez — "kodcu ve
        # qwen beraber" gibi sorgular yanlış modele düşmesin.
        al = _re.sub(r"[^a-z0-9]", "",
                     _fold((getattr(rec, "alias", "") or "").strip()))
        if al:
            if q == al:
                score = 100
            elif q.startswith(al) and len(q) - len(al) <= 4:
                score = 50
            else:
                score = 0
            if score and (best is None or score > best[0]):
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
    # Görüntü modeli uyarısı — VL serisi Türkçe sohbet için zayıf;
    # dejenerasyon (tekrarlayan paragraf) vakası görüldü.
    _tasks = [str(t) for t in (getattr(rec, "tasks", None) or [])]
    if ("görsel" in _tasks and "chat" not in _tasks
            and "kod" not in _tasks):
        warn_txt += ("\n\n💡 Not: Bu bir **görüntü modeli** — Türkçe "
                     "sohbet için sohbet/kod modellerine göre zayıf "
                     "kalabilir (tekrar veya halüsinasyon riski). "
                     "`/modeller` listesinden bir sohbet modeli "
                     "seçmek daha iyi sonuç verir.")
    prefix = ("Başka model istedin — en hafif uygun model seçildi: "
              if via_next else "")
    return {"reply": (prefix + f"✅ Aktif model: **{rec.name}** "
                      f"(profil: {rec.profile}, backend: {rec.backend})\n"
                      "Sohbet bu modelle devam edecek; ilk mesajda "
                      "belleğe yüklenecek (~birkaç dakika sürebilir)."
                      + warn_txt),
            "backend": "orchestrator", "model_id": rec.id}

def _split_ask_query(arg: str):
    """`/sor` argümanını (ModelRecord|None, soru) çiftine böler.

    `|` varsa sol taraf `_find_model`'a gider. Yoksa soldan büyüyen
    önekler KATI kuralla denenir — normalize alias/id/ad/dosya-adı
    eşitliği veya alias+ek; serbest substring YOK ("qwen" kazasını
    önler). İlk isabet model/soru sınırıdır.
    """
    arg = (arg or "").strip()
    if not arg:
        return None, ""
    if "|" in arg:
        left, right = arg.split("|", 1)
        rec = _find_model(left.strip())
        return (rec, right.strip()) if rec else (None, "")
    words = arg.split()
    if len(words) < 2:
        return None, ""
    from marjio.core.orchestrator import _fold  # noqa: PLC0415
    for i in range(1, len(words)):
        prefix = " ".join(words[:i])
        pn = re.sub(r"[^a-z0-9]", "", _fold(prefix))
        if len(pn) < 3:
            continue
        for rec in models.all(enabled_only=True):
            alias = re.sub(r"[^a-z0-9]", "",
                           _fold((getattr(rec, "alias", "") or "").strip()))
            ids = {re.sub(r"[^a-z0-9]", "", _fold(rec.id)),
                   re.sub(r"[^a-z0-9]", "", _fold(rec.name)),
                   re.sub(r"[^a-z0-9]", "",
                          _fold(Path(rec.path).stem if rec.path else ""))}
            hit = pn in ids or any(
                len(pn) >= 6 and pn in x for x in ids if x)
            if not hit and alias:
                hit = (pn == alias
                       or (pn.startswith(alias)
                           and len(pn) - len(alias) <= 4))
            if hit:
                return rec, " ".join(words[i:])
    return None, ""


def _ask_model(arg: str) -> dict:
    """`/sor <model> <soru>` — tek seferlik başka model sorgusu.

    Hedef model aktif seçilir, normal sohbet hattından (_chat_impl)
    cevap alınır, finally'de önceki aktif model geri yazılır —
    kalıcı model değişimi olmaz (sonraki mesajda eski model yeniden
    yüklenir, maliyet notu yanıtta belirtilir).
    """
    rec, question = _split_ask_query(arg)
    if rec is None:
        return {"reply": "Kullanım: `/sor <model> | <soru>` — örn. "
                "`/sor kodcu | bu fonksiyonu açıkla`. Model adını "
                "`/modeller` ile görebilirsin.",
                "backend": "orchestrator"}
    if not question:
        return {"reply": f"**{rec.name}** için soru yok — "
                f"`/sor {rec.alias or rec.name} | <sorunu>` yaz.",
                "backend": "orchestrator"}
    prev = _get_active_id()
    prev_name = ""
    if prev:
        p = models.get(prev)
        prev_name = p.name if p else prev
    try:
        if not rec.enabled:
            models.set_enabled(rec.id, True)
        _set_active_id(rec.id)
        journal.append("model", f"Tek seferlik sorgu: {rec.name}",
                       data={"model_id": rec.id, "via": "/sor"})
        body = ChatIn(message=question)
        res = _persist_chat(body, _chat_impl(body))
        reply = (res.get("reply") or "(boş yanıt)")
        return {"reply": f"🧠 **{rec.name}** diyor:\n\n{reply}\n\n"
                f"_— tek seferlik sorgu; aktif model "
                f"{prev_name or 'önceki'} adına döndü "
                f"(ilk mesajında yeniden yüklenecek)._",
                "backend": "orchestrator"}
    except Exception as e:  # noqa: BLE001
        return {"reply": f"Model sorgusu başarısız: {e}",
                "backend": "orchestrator"}
    finally:
        try:
            _set_active_id(prev)
        except Exception:  # noqa: BLE001
            pass


# Proaktif bağlam katmanı proactive.py'de — geriye uyumluluk
# için yeniden dışa aktarılır (C14).
from .proactive import (  # noqa: F401
    _DAYS_TR, _RECALL_TRIGGERS, _SUGGEST_TTL, _proactive_context,
    _proactive_items, _suggestions, _temporal_recall,
    _today_routine, _tool_health, _tool_health_note,
    _unfinished_checkpoints,
)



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
        for k in ("ctx_size", "n_gpu_layers"):
            if k in applied:
                notes.append(f"{k}: sonraki model yüklemesinde geçerli")
    elif group == "media":
        mv = settings.all().get("media", {})
        media.defaults = {k: mv.get(k) for k in
                          ("video_frames", "video_steps", "video_height",
                           "video_width", "video_guidance",
                           "image_prompt_suffix", "video_prompt_suffix")}
        media.vram_min_mb = int(mv.get("vram_min_mb", 9216))
        media.image_vram_min_mb = int(mv.get("image_vram_min_mb", 6144))
        media.ram_min_mb = int(mv.get("ram_min_mb", 12288))
        # comfyui_url/port ayrışmasını önle: kullanıcı yalnızca birini
        # elle ayarladıysa öteki ondan türetilir; ikisi de elle
        # ayarlıysa (veya hiçbiri ayarlı değilse) değerler aynen geçer.
        stored_mv = settings.stored("media")
        c_url, c_port = mv.get("comfyui_url"), int(
            mv.get("comfyui_port", 8188) or 8188)
        if "comfyui_url" not in stored_mv and "comfyui_port" in stored_mv:
            c_url = f"http://127.0.0.1:{c_port}"
        elif "comfyui_port" not in stored_mv and "comfyui_url" in stored_mv:
            m = re.search(r":(\d+)(?:/|$)", str(c_url or ""))
            if m:
                c_port = int(m.group(1))
        media.comfyui_configure(
            autostart=mv.get("comfyui_autostart", True),
            url=c_url,
            port=c_port,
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
        # media_root: medya servisinin kök sabitlerini yeni köke
        # eşitler — metotlar modül globalini çağrı anında okuduğu için
        # bir sonraki medya işleminde geçerli olur; media_cli alt
        # süreci de MARJIO_MEDIA_ROOT env'iyle aynı kökü görür.
        mroot = str(applied.get("media_root") or "").strip()
        if mroot:
            import marjio.core.media as _med  # noqa: PLC0415
            import marjio.core.media_janitor as _mj  # noqa: PLC0415
            _med.MEDIA_ROOT = Path(mroot)
            _med.OUT_DIR = _med.MEDIA_ROOT / "out"
            _med.DEFAULT_PYTHON = (_med.MEDIA_ROOT / "runtime" /
                                   "media-venv" / "Scripts" /
                                   "python.exe")
            media.python = _med._default_python()
            _mj.MEDIA_ROOT = _med.MEDIA_ROOT
            _mj.OUT_ROOTS = [_med.MEDIA_ROOT / "out",
                             _med.MEDIA_ROOT / "audio" / "out",
                             _med.MEDIA_ROOT / "video" / "out"]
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

_AUTOLOAD_DONE = False

def startup_autoload(*, background: bool = True) -> bool:
    """models.auto_load_on_start açıksa aktif modeli arka planda yükler.

    Ayar daha önce hiçbir tüketicisi olmayan ölü bir anahtardı —
    'Açılışta modeli yükle' vaadi gerçekleşmiyordu. Süreç başına
    bir kez çalışır; pytest'te ve MARJIO_SKIP_COMFY_START=1'de
    (test ortamında model spawn etme) atlanır. Ollama kayıtları
    ensure_running+warmup ile, GGUF'ler _load_args+ensure_model ile.
    """
    global _AUTOLOAD_DONE
    if _AUTOLOAD_DONE:
        return False
    _AUTOLOAD_DONE = True
    if (os.environ.get("MARJIO_SKIP_COMFY_START") == "1"
            or "pytest" in sys.modules):
        return False
    if not bool(settings.get("models", "auto_load_on_start", False)):
        return False

    def _go() -> None:
        try:
            rec = _active_model(prefer_chat=True)
            if rec is None or not rec.enabled:
                return
            if rec.backend == "ollama":
                st = ollama.ensure_running(wait=30.0)
                if st.get("ok"):
                    ollama.warmup(_ollama_model_name(rec))
                journal.append("model",
                               f"Açılışta model ısıtıldı: {rec.name}",
                               data={"model_id": rec.id,
                                     "backend": "ollama",
                                     "ok": bool(st.get("ok"))})
                return
            if rec.backend != "gguf" or not Path(rec.path).exists():
                return
            la = _load_args(rec.path,
                            ctx_override=getattr(rec, "ctx_size", 0)
                            or None)
            res = llm.ensure_model(rec.path,
                                   n_gpu_layers=la["n_gpu_layers"],
                                   ctx_size=la["ctx_size"],
                                   extra_args=la["extra_args"])
            journal.append("model",
                           f"Açılışta model yüklendi: {rec.name}",
                           data={"model_id": rec.id, "backend": "gguf",
                                 "ok": bool(res.get("ok")),
                                 "error": res.get("error")})
        except Exception as e:  # noqa: BLE001 — açılış engellenmemeli
            journal.append("system",
                           f"Otomatik model yükleme hatası: {e}")

    if background:
        from marjio.core import jobs
        jobs.start("model-autoload", "Açılışta model yükleme", _go)
    else:
        _go()
    return True


@app.on_event("startup")
def _on_startup_autoload() -> None:
    """Gerçek açılışta auto_load_on_start açıksa modeli hazırla."""
    startup_autoload()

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
