"""Deterministik niyet işleyicileri — _impl_intents.py'den ayrıldı (C12).

_dispatch_intent içindeki saf-if dalları üç gruba toplandı; her grup
`intent` alır, eşleşen araç için yanıt dict'i döndürür, eşleşme
yoksa None — böylece _dispatch_intent'teki orijinal sıralama ve
custom:/forge_tool yeniden-yazım fallthrough'u birebir korunur.

Not: custom:→run_command ve forge_tool argüman normalizasyonu
KASITLI olarak _impl_intents.py'de kaldı — intent/tool'u yeniden
yazıp _TOOL_MAP fallback'ine düşmeleri gerekiyor.
"""
from __future__ import annotations

import ast
import json
import queue
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel

from marjio.server import app as _srv

for _n in ('Action', 'ActionType', 'ChatIn', 'MAX_TOOL_ROUNDS', 'ToolCallIn', '_PENDING_LOCK', '_TOOL_MAP', '_active_model', '_activity', '_activity_done', '_approve_pending', '_brief_reply', '_checkpoint_reply', '_clipboard', '_create_project', '_extract_video_frames', '_get_active_id', '_gpu_busy_reply', '_list_models_reply', '_load_args', '_load_session_history', '_mcp', '_mode_enum', '_model_fit_warning', '_model_status_reply', '_ollama_model_name', '_pending_save', '_pending_tools', '_proactive_context', '_reject_pending', '_report_reply', '_research_query', '_weekly_report', '_stt_lang', '_switch_model', '_temporal_recall', '_tools_mod', '_tts_voice', '_video_intent_path', '_vision_args', '_watchfolders', 'agentruns', 'app', 'compress_agent_messages', 'conversations', 'customtools', 'devam_note', 'engine', 'journal', 'llm', 'media', 'memory', 'model_messages', 'models', 'norm_special', 'normalize_path', 'ollama', 'persona', 'planner', 'reminders', 'rule_intent', 'run_agent', 'settings', 'skillpacks', 'special_label', 'special_names', 'tools', 'verify_claims', 'workspaces'):
    try:
        globals()[_n] = getattr(_srv, _n)
    except AttributeError:
        pass


from ._impl_helpers import (
    _norm_special, _reminder_mutation, _reminder_when,
    _sources_from_result, _verify_python,
)


def _h_info_intents(intent: dict):
    """_dispatch_intent dal grubu — eşleşme yoksa None."""
    tool = intent.get("tool")

    if tool == "autonomy_status":
        # Aktif otonomi envanteri — deterministik, model halüsinasyonu yok
        try:
            rems = reminders.list()
            agent_rems = [r for r in rems
                          if (r.get("schedule") or {}).get("action") == "agent"]
            daily = [r for r in rems
                     if (r.get("schedule") or {}).get("type") == "daily"]
            watches = _watchfolders.list_watches()
            bdays = int(settings.get("system", "backup_interval_days", 0)
                        or 0)
            packs = len(skillpacks.list_packs())
            pend = len(_pending_tools)
            # S11 — otonomi metni gerçek ayarlardan okunur; "tam otonomi
            # kapalı" iddiası social_autonomy=otomatik ile yalan olmasın.
            autonomy = str(settings.get("policy", "social_autonomy", "onay")
                           or "onay")
            social_appr = settings.get("policy", "require_approval_social",
                                       True)
            if autonomy == "otomatik" and social_appr is not False:
                autonomy = "onay"   # açık require_approval_social kazanır
            max_h = int(settings.get("policy", "social_max_posts_hour", 0) or 0)
            max_d = int(settings.get("policy", "social_max_posts_day", 0) or 0)
            autonomy_note = (
                "Otomatik paylaşım AÇIK — içerik hattı ve zamanlanmış "
                f"postlar onaysız yayınlanır (saatlik {max_h or '∞'}, "
                f"günlük {max_d or '∞'} post limiti)."
                if autonomy == "otomatik" else
                "Sosyal paylaşımlar onayına düşer (otomatik mod kapalı).")
            lines = [
                "**Otonomi Durumu**\n",
                f"- 🤖 Zamanlanmış ajan görevleri: **{len(agent_rems)}**"
                + ("" if agent_rems else " — `/hatirlat <metin> | "
                   "gorev/gunluk <saat>` ile kurulur"),
                f"- 📅 Günlük hatırlatmalar: **{len(daily)}**",
                f"- 📁 İzlenen klasörler: **{len(watches)}**"
                + ("" if watches else " — `/api/watch` ile eklenir"),
                f"- 💾 Otomatik yedekleme: **{'açık (' + str(bdays) + ' günde bir)' if bdays else 'kapalı'}**",
                f"- 📦 Skill paketleri: **{packs}**",
                f"- 🛡 Bekleyen onay: **{pend}**",
                f"- 🔓 Sosyal özerklik: **{autonomy}** — {autonomy_note}",
                "\n**Eklenebilecekler:** periyodik ajan raporu "
                "(`/hatirlat ... | agent`), klasör izleme + kod taraması, "
                "otomatik yedekleme (Ayarlar → Sistem), skill paketleri "
                "(Yetenekler paneli). Onay gerektiren dosya/komut/silme "
                "işleri her zaman senin onayından geçer; sosyal paylaşım "
                "özerkliği yukarıdaki ayarla yönetilir.",
            ]
            return {"reply": "\n".join(lines), "backend": "orchestrator"}
        except Exception as e:
            return {"reply": f"Otonomi durumu okunamadı: {e}",
                    "backend": "orchestrator"}

    if tool == "model_status":
        return _model_status_reply()

    if tool == "settings_info":
        m = settings.all().get("models", {})
        u = settings.all().get("ui", {})
        return {"reply":
                "**Bağlam (context) limitin:** "
                f"`{m.get('ctx_size', 8192)}` token — Ayarlar → Modeller → "
                "Bağlam boyutu'ndan değiştirilir (değişiklik sonraki model "
                "yüklemesinde geçerli).\n\n"
                "**Yanıt süresi:** her yanıtın altında `mod · backend · "
                "süre · ctx %` olarak görünür (örn. `30sn · ctx %1`).\n\n"
                f"**Yetki modu:** {settings.get('policy','mode','kisitli')} "
                f"· **Tema:** {u.get('theme','dark')}",
                "backend": "orchestrator"}

    if tool == "model_suggest":
        recs = [m for m in models.all() if m.enabled]
        sug = []
        for m in recs:
            tag = []
            if getattr(m, "mmproj", None):
                tag.append("görsel")
            if "coder" in (m.id or "") or "code" in (m.id or ""):
                tag.append("kod")
            if "vl" in (m.id or ""):
                tag.append("görsel")
            if not tag:
                tag = ["genel"]
            sug.append(f"- **{m.name or m.id}** (`{m.id}`) — {', '.join(tag)}")
        return {"reply": "**Model önerisi** (işe göre seçim senin onayında):\n\n"
                + "\n".join(sug or ["- Kayıtlı model yok"])
                + "\n\nDeğiştirmek için: `modeli X yap` ya da Ayarlar → Modeller.",
                "backend": "orchestrator"}

    if tool == "switch_model":
        return _switch_model(intent.get("model", ""))

    if tool == "list_models":
        return _list_models_reply()
    return None


def _h_media_intents(intent: dict):
    """_dispatch_intent dal grubu — eşleşme yoksa None."""
    tool = intent.get("tool")

    if tool == "tts":
        text = (intent.get("text") or "").strip()
        if not text:
            return {"reply": "Söylenecek metin boş.", "backend": "medya"}
        out = str(Path(r"E:\JarvisCoreModels\out")
                  / f"tts_{int(time.time())}.wav")
        res = media.synthesize(text, out_path=out, voice=_tts_voice())
        journal.append("media", f"TTS (doğal dil): {len(text)} krk",
                       data={"ok": res.get("ok")})
        if not res.get("ok"):
            return {"reply": f"Ses sentezi başarısız: {res.get('error')}",
                    "backend": "medya"}
        return {"reply": f"🔊 `{res.get('path')}`", "backend": "medya",
                "artifacts": [{"type": "audio", "path": res.get("path")}]}

    if tool == "stt":
        path = intent.get("path") or ""
        if not Path(path).exists():
            return {"reply": f"Dosya bulunamadı: `{path}`", "backend": "medya"}
        res = media.transcribe(path, language=_stt_lang())
        journal.append("media", f"STT (doğal dil): {Path(path).name}",
                       data={"ok": res.get("ok")})
        if not res.get("ok"):
            return {"reply": f"Transkripsiyon başarısız: {res.get('error')}",
                    "backend": "medya"}
        return {"reply": f"🎙️ {res.get('text','')}", "backend": "medya"}

    if tool == "video":
        prompt = (intent.get("prompt") or "").strip()
        if not prompt:
            return {"reply": "Video prompt'u boş.", "backend": "medya"}
        if not (media.status().get("video") or {}).get("ready"):
            return {"reply": "Video modeli henüz hazır değil "
                             "(Wan2.2 iniyor).", "backend": "medya"}
        gate = _gpu_busy_reply(force=bool(intent.get("force")))
        if gate:
            return gate
        from marjio.core import series as _sr_v  # noqa: PLC0415
        _vp, _vsid = _sr_v.extract(prompt)
        res = media.generate_video(_vp, series=_vsid or None)
        if not res.get("ok"):
            return {"reply": f"Video başlatılamadı: {res.get('error')}",
                    "backend": "medya"}
        journal.append("media", f"Video (doğal dil): {prompt[:80]}",
                       data={"job_id": res.get("job_id")})
        warn = (f"\n\n⚠️ {res['warning']}" if res.get("warning") else "")
        return {"reply": f"🎬 Video işi `{res.get('job_id')}` — durum: "
                         f"`/api/media/video/{res.get('job_id')}`" + warn,
                "backend": "medya",
                "artifacts": [{"type": "video_job",
                               "job_id": res.get("job_id")}]}

    if tool == "image":
        prompt = (intent.get("prompt") or intent.get("query")
                  or intent.get("text") or "").strip()
        if not prompt:
            return {"reply": "Görsel prompt'u boş.", "backend": "medya"}
        if not (media.status().get("image") or {}).get("ready"):
            return {"reply": "Görsel modeli hazır değil — Z-Image-Turbo "
                             "dosyaları veya ComfyUI eksik.",
                    "backend": "medya"}
        gate = _gpu_busy_reply(force=bool(intent.get("force")))
        if gate:
            return gate
        prompt, count = media.parse_batch(prompt)
        from marjio.core import series as _sr_i  # noqa: PLC0415
        _ip, _isid = _sr_i.extract(prompt)
        prompt = _ip
        jobs_out = []
        for i in range(count):
            kw = {"seed": (int(time.time() * 1000) % 2**31) + i} \
                if count > 1 else {}
            res = media.generate_image(prompt, series=_isid or None,
                                       **kw)
            if not res.get("ok"):
                break
            jobs_out.append(res)
        if not jobs_out:
            return {"reply": f"Görsel başlatılamadı: {res.get('error')}",
                    "backend": "medya"}
        journal.append("media", f"Görsel (doğal dil): {prompt[:80]}",
                       data={"job_ids": [j.get("job_id")
                                        for j in jobs_out],
                             "count": len(jobs_out)})
        ids = "`, `".join(j.get("job_id") for j in jobs_out)
        return {"reply": f"🖼️ {len(jobs_out)} görsel işi `{ids}` — "
                         "durum: `/api/media/jobs` (kind=image)",
                "backend": "medya",
                "artifacts": [{"type": "image_job",
                               "job_id": j.get("job_id")}
                              for j in jobs_out]}

    if tool == "spellcheck":
        from marjio.core import turkish as _tr
        text = (intent.get("text") or intent.get("query")
                or intent.get("content") or "").strip()
        if not text:
            return {"reply": "Denetlenecek metin boş — neyi kontrol "
                    "etmemi istiyorsun?", "backend": "orchestrator"}
        rep = _tr.analyze(text)
        fixed = _tr.correct(text)
        journal.append("tool", f"Yazım denetimi: {text[:60]}",
                       data={"is_turkish": rep.get("is_turkish"),
                             "errors": len(rep.get("errors") or [])})
        if rep["is_turkish"] is False and rep["ok"]:
            return {"reply": "ℹ️ Metin Türkçe görünmüyor — yazım "
                    "denetimi Türkçe sözlüğe göre çalışır, öneri "
                    "çıkmadı.", "backend": "orchestrator"}
        if rep["ok"]:
            return {"reply": f"✅ Yazım denetimi temiz görünüyor "
                    f"({rep['dict_size']} kelimelik sözlük).",
                    "backend": "orchestrator"}
        lines = ["**Yazım denetimi** — olası hatalar:\n"]
        if rep.get("is_turkish") is False:
            lines.append("> ⚠️ Metin Türkçe görünmüyor — öneriler "
                         "güvenilir olmayabilir.\n")
        for e in rep["errors"][:10]:
            sug = ", ".join(f"`{s}`" for s in e["suggestions"])
            lines.append(f"- `{e['word']}` → {sug}")
        if fixed != text:
            lines += ["", f"**Önerilen düzeltme:**\n```\n{fixed}\n```",
                      "\n> Düzeltmeyi onaylarsan uygulayabilirim — "
                      "Türkçe eklemeli dilde nadiren hata olabilir."]
        return {"reply": "\n".join(lines), "backend": "orchestrator"}
    return None


def _h_det_status(intent: dict):
    """_dispatch_intent dal grubu — eşleşme yoksa None."""
    tool = intent.get("tool")

    if tool == "greeting_info":
        now = datetime.now()
        hour = now.hour
        if hour < 6:
            greet = "İyi geceler"
        elif hour < 12:
            greet = "Günaydın"
        elif hour < 18:
            greet = "İyi günler"
        else:
            greet = "İyi akşam"
        extras: list[str] = []
        try:
            pend = len(_pending_tools)
            if pend:
                extras.append(f"**{pend}** onay bekliyor")
            from marjio.core import jobs as _jobs
            run_jobs = [j for j in _jobs.list_jobs(20)
                        if j.get("status") == "running"]
            if run_jobs:
                extras.append(f"**{len(run_jobs)}** arka plan işi "
                              "sürüyor")
        except Exception:
            pass
        tail = (" — " + ", ".join(extras) + ".") if extras else ""
        return {"reply": (f"{greet}! Ben Marjio{tail}\n\n"
                          "Size nasıl yardımcı olabilirim?"),
                "backend": "orchestrator"}

    if tool == "datetime_info":
        now = datetime.now()
        gunler = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma",
                  "Cumartesi", "Pazar"]
        aylar = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
                 "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
        return {"reply": (f"🕐 **{now.strftime('%H:%M')}** — "
                f"{now.day} {aylar[now.month - 1]} {now.year}, "
                f"{gunler[now.weekday()]}"),
                "backend": "orchestrator"}

    if tool == "version_info":
        from marjio import __version__ as _ver
        try:
            from marjio.server.routes.releases import _latest_version
            latest = _latest_version()
        except Exception:
            latest = _ver
        try:
            vt = lambda s: tuple(int(x) for x in
                                 re.findall(r"\d+", str(s))[:3])
            upd = "güncel" if vt(latest) <= vt(_ver) else \
                f"yeni sürüm mevcut: **{latest}**"
        except Exception:
            upd = ""
        return {"reply": f"Marjio **v{_ver}**" +
                (f" — {upd}" if upd else ""),
                "backend": "orchestrator"}

    if tool == "system_status":
        try:
            from marjio.core import jobs as _jobs
            run_jobs = [j for j in _jobs.list_jobs(20)
                        if j.get("status") == "running"]
            pend = len(_pending_tools)
            lines = ["**Sistem Durumu**\n",
                     f"- ⚙ Yetki modu: `{settings.get('policy', 'mode', 'kisitli')}`",
                     f"- 🛠 Bekleyen onay: **{pend}**",
                     f"- ⚙️ Çalışan arka plan işi: **{len(run_jobs)}**"]
            try:
                mst = _model_status_reply()
                r = mst.get("reply", "") if isinstance(mst, dict) \
                    else str(mst)
                if r:
                    lines.append("\n" + r[:900])
            except Exception:
                pass
            return {"reply": "\n".join(lines), "backend": "orchestrator"}
        except Exception as e:
            return {"reply": f"Durum okunamadı: {e}",
                    "backend": "orchestrator"}

    if tool == "jobs_status":
        try:
            from marjio.core import jobs as _jobs
            items = _jobs.list_jobs(12)
            if not items:
                return {"reply": "⚙️ Arka plan işi yok — her şey temiz.",
                        "backend": "orchestrator"}
            em = {"running": "⏳", "done": "✅", "failed": "❌",
                  "interrupted": "⚠️"}
            lines = ["**Arka plan işleri**\n"]
            for j in items:
                ic = em.get(j.get("status"), "•")
                det = str(j.get("detail") or "")[:90]
                lines.append(
                    f"- {ic} **{j.get('label') or j.get('id', '?')}**"
                    f" ({j.get('kind', '')})"
                    + (f" — {det}" if det else ""))
            lines.append("\n_detay: /isler veya Görevler paneli_")
            return {"reply": "\n".join(lines), "backend": "orchestrator"}
        except Exception as e:
            return {"reply": f"İş listesi okunamadı: {e}",
                    "backend": "orchestrator"}

    if tool == "mcp_status":
        try:
            srv = _mcp.status()
            if not srv:
                return {"reply": "🔌 Kayıtlı MCP sunucusu yok — "
                        "Yetenekler → MCP'den ekleyebilirsin.",
                        "backend": "orchestrator"}
            lines = ["**MCP Sunucuları**\n"]
            for s in srv:
                pr = s.get("probe") or {}
                if s.get("connected"):
                    ic, extra = "🟢", f"{s.get('tools', 0)} araç"
                elif pr.get("ok") is False:
                    ic, extra = "🟡", f"bağlanamadı: {str(pr.get('error'))[:60]}"
                else:
                    ic, extra = "⚪", "kapalı" if not s.get("enabled") \
                        else "test edilmedi"
                lines.append(f"- {ic} **{s.get('name') or s.get('id')}**"
                             f" — {extra}")
            return {"reply": "\n".join(lines), "backend": "orchestrator"}
        except Exception as e:
            return {"reply": f"MCP durumu okunamadı: {e}",
                    "backend": "orchestrator"}

    if tool == "project_status":
        try:
            projs = workspaces.list_projects()
            runs = agentruns.runs.list(limit=3)
            lines = ["**Proje Durumu**\n"]
            if not projs:
                lines.append("- Kayıtlı proje yok.")
            for pr in projs[:6]:
                tasks = workspaces.list_tasks(pr["id"])
                done_st = {"tamamlandi", "iptal", "done", "completed"}
                open_t = [t for t in tasks
                          if t.get("status") not in done_st]
                lines.append(f"- 📁 **{pr.get('name')}** — "
                             f"`{pr.get('root_path', '')}`")
                if tasks:
                    lines.append(f"  - görev: {len(tasks) - len(open_t)}"
                                 f"/{len(tasks)} tamam")
                for t in open_t[:3]:
                    lines.append(f"  - ⬜ {t.get('title', '?')}")
            if runs:
                r0 = runs[0]
                msg = str(r0.get("message") or "")[:90]
                lines.append(f"\n🤖 Son ajan çalışması: **{msg}** — "
                             f"{r0.get('status', '?')}")
            return {"reply": "\n".join(lines), "backend": "orchestrator"}
        except Exception as e:
            return {"reply": f"Proje durumu okunamadı: {e}",
                    "backend": "orchestrator"}
    return None




# Late-binding: testler bu app store'larını yeniden bağlayabilir.
# Üstteki import-anı kopyası anlık görüntü olmasın.
from marjio.server._app_proxy import (  # noqa: E402
    AppObjectProxy as _AppObjectProxy,
    PendingToolsProxy as _PendingToolsProxy,
)
for _store_name in ("journal", "memory", "workspaces", "models",
                    "reminders", "settings", "tools", "conversations",
                    "persona", "agentruns", "customtools", "skillpacks",
                    "planner", "llm", "ollama", "media",
                    "_mcp", "_clipboard", "_watchfolders", "_tools_mod"):
    globals()[_store_name] = _AppObjectProxy(_store_name)
_pending_tools = _PendingToolsProxy()

# Testler bu isimleri _impl modülü üzerinden patch'ler — oraya delege et.
from marjio.server._app_proxy import (  # noqa: E402
    ImplObjectProxy as _ImplObjectProxy,
    ImplPendingToolsProxy as _ImplPendingToolsProxy,
)
engine = _ImplObjectProxy("engine")
_pending_save = _ImplObjectProxy("_pending_save")
_pending_tools = _ImplPendingToolsProxy()
