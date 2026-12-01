"""Slash-komut handler grupları — _impl_toolreply.py'den ayrıldı (C15).

_tool_reply'deki ~30 `cmd ==` dalı üç gruba toplandı; her grup
(cmd, arg, project_id) alır, eşleşen komut için yanıt dict'i
döndürür, eşleşme yoksa None. `/arastir` ailesi _SLASH_EXIT
sentinel'i döner — _tool_reply bunu "normal akışa bırak" (None)
olarak yorumlar.

`run`/`usage` iç fonksiyonları modül seviyesine taşındı
(_slash_run/_slash_usage) — davranış birebir aynı.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from marjio.server import app as _srv

for _n in ('Action', 'ActionType', 'ChatIn', 'MAX_TOOL_ROUNDS', 'ToolCallIn', '_PENDING_LOCK', '_TOOL_MAP', '_active_model', '_activity', '_activity_done', '_approve_pending', '_ask_model', '_brief_reply', '_checkpoint_reply', '_clipboard', '_iyilestir_command', '_create_project', '_extract_video_frames', '_get_active_id', '_gpu_busy_reply', '_list_models_reply', '_load_args', '_load_session_history', '_mcp', '_mode_enum', '_model_fit_warning', '_model_status_reply', '_ollama_model_name', '_pending_save', '_pending_tools', '_proactive_context', '_reject_pending', '_report_reply', '_research_query', '_weekly_report', '_stt_lang', '_switch_model', '_temporal_recall', '_tools_mod', '_tts_voice', '_video_intent_path', '_vision_args', '_watchfolders', '_wt_reply', '_dod_reply', 'agentruns', 'app', 'compress_agent_messages', 'conversations', 'counterpredict', 'customtools', 'devam_note', 'engine', 'errordetect', 'intent_graph', 'journal', 'llm', 'media', 'memory', 'model_messages', 'models', 'norm_special', 'normalize_path', 'ollama', 'persona', 'planner', 'procedures', 'reminders', 'rule_intent', 'run_agent', 'settings', 'skillpacks', 'special_label', 'special_names', 'tools', 'verify_claims', 'workspaces'):
    try:
        globals()[_n] = getattr(_srv, _n)
    except AttributeError:
        pass

from ._impl_helpers import _split_first_arg  # noqa: E402
from ._impl_tools import _format_tool_result  # noqa: E402
from ._impl_intents import (  # noqa: E402
    _dispatch_intent, _hatirlat_command, _karakter_command, _ruh_command,
)
from ._impl_team import (  # noqa: E402
    _run_swarm, _swarm_revise,
)


# Store'lar _impl üzerinden çözülür — testler `_impl.conversations`
# gibi isimleri monkeypatch'ler; ImplObjectProxy çağrı anında
# _impl attribute'una, yoksa app'e düşer.
from marjio.server._app_proxy import (  # noqa: E402
    ImplObjectProxy as _ImplObjectProxy,
    ImplPendingToolsProxy as _ImplPendingToolsProxy,
)
for _store_name in ("journal", "memory", "workspaces", "models",
                    "reminders", "settings", "tools", "conversations",
                    "persona", "agentruns", "customtools", "skillpacks",
                    "planner", "llm", "ollama", "media",
                    "_mcp", "_clipboard", "_watchfolders", "_tools_mod"):
    globals()[_store_name] = _ImplObjectProxy(_store_name)
engine = _ImplObjectProxy("engine")
_pending_save = _ImplObjectProxy("_pending_save")
_pending_tools = _ImplPendingToolsProxy()


_SLASH_EXIT = object()  # "normal akışa bırak" sentinel'i


_HELP_TEXT = """Komutlar (sohbetten, model gerekmez):

• `/ls [yol]` — klasör listele. Ör: `/ls C:\\JarvisCore`
• `/oku <yol>` — dosya oku. Ör: `/oku src\\marjio\\policy\\engine.py`
• `/yaz <yol> <içerik>` — dosya yaz/güncelle (diff gösterilir).
  Ör: `/yaz C:\\proje\\not.txt Merhaba dunya`
  Boşluklu yol için tırnak: `/yaz "C:\\Belgelerim\\not.txt" içerik`
• `/calistir <komut>` — terminal komutu çalıştır. Ör: `/calistir dir C:\\proje`
• `/ara <desen> [yol]` — dosya ara. Ör: `/ara *.py C:\\JarvisCore\\src`
• `/konus <metin>` — metni Türkçe sesle WAV'e çevir (Piper TTS)
• `/dinle <ses-yolu>` — ses dosyasını metne çevir (Whisper STT)
• `/video <prompt>` — metinden kısa video üretimini başlat (Wan2.2)
• `/resim <prompt>` — metinden görsel üret (Z-Image-Turbo, ComfyUI)
• `/yazim <metin>` — Türkçe yazım denetimi (öneri üretir, değiştirmez)
• `/model <ad>` — aktif modeli değiştir. Ör: `/model ornith`
• `/modeller` — model envanterini listele
• `/onay` / `/onay-tum` / `/reddet` — onay bekleyen işlemleri onayla veya iptal et.
• `/ozet` — son 24 saatin brifingi (sohbet, dosyalar, kararlar).
• `/rapor [gün]` — son N günün (varsayılan 7) markdown aktivite raporu;
  `data/reports/` altına dosya olarak kaydedilir.
• `/hafta` — satışa dönük tek sayfalık haftalık özet (aktivite,
  öne çıkan işler, konular, test sağlığı, yarım işler, öneriler);
  `data/reports/haftalik-*.md` olarak kaydedilir.
• `/hatirlat <metin> | <tip> <saat> [ek]` — hatırlatma/otomasyon kur.
• `/hatirla <tercih>` — kalıcı kullanıcı tercihi kaydet (persona).
• `/derin <mesaj>` — isteği derin profile sahip modele zorla (Ornith).
• `/test` — proje kökünde `python -m pytest -q` çalıştır.
• `/pano` — son kopyalanan metinleri listele (akıllı pano geçmişi).
• `/checkpoint [klasör]` — git reposunda değişiklikleri commit'le.
• `/wt` — git worktree izolasyonu (Mimar+): `/wt baslat <ad> [görev]`
  repo değişikliklerini izole worktree'de çalıştırır, `/wt bitir <ad>`
  merge eder, `/wt iptal <ad>` siler, `/wt kapat` yönlendirmeyi durdurur.
• `/dod` — DoD hedefleri (Efsane+): `/dod <ad> | <koşul> | <hedef>`
  koşul sağlanana kadar arka planda ajan turu çalıştırır. Koşul:
  `pytest` · `dosya <yol>` · `icerik <yol> <metin>` · `komut <cmd>`;
  `/dod dur|sil <ad>` yönetir.
• `/iyilestir` — self-improve (Efsane+): son 24 saatin tekrarlayan
  hata kalıplarını izole worktree'de ajan görevine dönüştürür;
  `/wt bitir|iptal <ad>` ile sonuçlandırılır.
• `/ruh [mod]` — kişilik/mizah modu: kuru, normal, espri, resmi, ruh.
• `/plan <istek>` — çok adımlı işi alt adımlara bölüp sırayla çalıştır.
• `/bol <görev>` — görevi planlayıcıya böldürür; her alt görevi izole
  bağlamlı ayrı bir alt-ajan yapar, sonra sentezler (swarm-lite).
• `/ajan <rol> <görev>` — tek subagent profiliyle ajan turu.
  Roller: arastirmaci, kodcu, testci, incelemeci, guvenlik, veri,
  cevirmen, planlayici. Ör: `/ajan kodcu src\\x.py dosyasına retry ekle`
• `/plan-duzelt <ne değişsin>` — plan onayı bekleyen swarm planını
  revize ettirir (Ayarlar→Swarm→Plan onayı açıkken).
  Tipler: `gunluk`, `haftalik` (ek: gun listesi "0-4" veya "pzt,car"),
  `yillik` (ek: "AA-GG"), `birkez` (ek: "YYYY-MM-DD"),
  `ozel:<gun-adi>` (örn. `ozel:ramazan_bayrami`), `brifing` (günlük özet),
  `video` (ek: prompt — zamanlanmış video üretimi),
  `zincir` (ek: isteğe bağlı gün listesi — haftalık çok bölümlü brifing:
  aktivite + proje sağlığı + hatırlatmalar + özel gün).
  Ör: `/hatirlat Sabah ozeti gonder | brifing 08:00`
      `/hatirlat Toplanti | haftalik 09:00 0,2,4`
      `/hatirlat Haftalik brifing | zincir 09:00`

• `/isler` — arka plan işlerini listele (indirme/üretim kuyruğu).
• `/otonom <görev>` — otonom ajan (smolagents): görevi arka planda
  adım adım kendi araçlarıyla yapar; `/isler` ile izle.
• `/mcp` — MCP sunucularının bağlantı/araç durumunu göster.
• `/surum` — uygulama sürümünü göster.
• `/neden` — son turun karar izini göster (rota, bağlam, araçlar,
  sağlık skoru). `/why` aynı işi yapar.
• `/karakter` — karakter seviyesi: XP, form, açılan yetenekler ve
  'neden bu seviyedesin' dökümü (Toz→Çırak→Usta→Mimar→Efsane).

Yetki: her komut önce politika motorundan geçer. Riskli eylemler
(sistem klasörü, korumalı proje, silme, kurulum vb.) önce onay ister;
finansal hedefler her zaman engellenir. Mod: Yasak / Kısıtlı / Serbest."""


def _slash_run(**kw):
    global _pending_tools
    body = ToolCallIn(**kw)
    # Ürün profili gating — slash-komutları _dispatch_intent'i
    # atladığı için burada da aynı kontrol gerekir.
    try:
        from marjio.core import profile as _prof  # noqa: PLC0415
        if not _prof.tool_allowed(body.tool):
            return {"reply": (f"🔒 `{body.tool}` aracı mevcut "
                    f"**{_prof.current()}** profiline dahil "
                    "değil — bu özellik üst pakette."),
                    "backend": "arac"}
    except Exception:
        pass
    result = _TOOL_MAP[body.tool](tools, body)
    data = result.data
    if data.get("pending_approval"):
        with _PENDING_LOCK:
            _pending_tools.append({k: v for k, v in kw.items()
                                   if v is not None})
            # O3 — politika motorunun gerekçesi/risk sınıfı kartta gösterilir
            _pending_tools[-1].update({
                "reason": str(data.get("reason") or "")[:300],
                "risk": str(data.get("risk") or data.get("risk_class")
                            or data.get("location_class") or "")[:60],
                "rule": str(data.get("policy_rule") or "")[:120],
            })
            _pending_tools[-1]["_ts"] = time.time()
            _pending_save()
    return {"reply": _format_tool_result(result), "backend": "arac",
            "tool": result.to_dict()}


def _slash_usage(text: str):
    return {"reply": f"Kullanım hatası: {text}\n\n{_HELP_TEXT}",
            "backend": "arac"}


def _run_plan(text: str, project_id: str | None = None,
              force: bool = False):
    """Çok adımlı isteği planlayıp adım adım çalıştırır (orkestra şefi).

    Deterministik adımlar rule_intent → _dispatch_intent hattından;
    niyete çevrilemeyen adımlar _chat_impl'e geri çağrılır (tam model
    ajanı — araçlarıyla birlikte). force=True → /plan komutu: tüm
    adımlar modele bile gidebilir. En az bir deterministik adım
    yoksa ve force değilse None döner (normal akışa bırakılır).
    """
    steps = planner.split_steps(text)
    if len(steps) < 2:
        return None
    # Plan adımları cümle parçalarıdır — bağlam kaybolunca kural
    # niyetleri yanlış pozitif üretir ("projede ... başlatmanın" →
    # create_project; "değiştirdiğini" → write_file ile dosya üzerine
    # yazma vakası yaşandı). Yıkıcı/yan etkili niyetler plan adımında
    # deterministik çalıştırılmaz; model adımına düşer.
    _PLAN_BLOCKED = {"create_project", "write_file", "delete_path",
                     "create_dir", "run_command", "system_install",
                     "prepare_project", "add_task", "schedule_reminder"}
    # Ön tarama: hiçbiri niyete çevrilemiyorsa bu plan değil,
    # normal sohbete bırak ("önce kahvaltı sonra işe git" gibi)
    parsed = []
    for st in steps:
        intent = rule_intent(st)
        if intent and intent.get("tool") in _PLAN_BLOCKED:
            intent = None
        parsed.append((st, intent))
    if not force and not any(intent for _, intent in parsed):
        return None

    lines = [f"🧭 **Plan: {len(steps)} adım**", ""]
    done = skipped = model_steps = 0
    for i, (st, intent) in enumerate(parsed, 1):
        lines.append(f"**{planner.step_label(i, st)}**")
        if intent is not None:
            try:
                out = _dispatch_intent(intent, project_id)
                reply = str(out.get("reply", ""))
                snippet = "\n".join("   " + l for l in reply.splitlines()[:6])
                lines.append(snippet or "   _(boş sonuç)_")
                done += 1
                continue
            except Exception as e:  # noqa: BLE001 — adım hatası planı durdurmaz
                lines.append(f"   ⚠ Adım hatası: {e}")
                skipped += 1
                continue
        # Model adımı — kuralın tanımadığı istek tam ajan döngüsüne
        try:
            sub = ChatIn(message=st, project_id=project_id, no_plan=True)
            res = _srv._chat_impl(sub)
            reply = str(res.get("reply", ""))
            snippet = "\n".join("   🤖 " + l for l in reply.splitlines()[:6])
            lines.append(snippet or "   _(boş yanıt)_")
            done += 1
            model_steps += 1
        except Exception as e:  # noqa: BLE001
            lines.append(f"   ⚠ Model adımı hatası: {e}")
            skipped += 1
    extra = f", {model_steps} model adımı" if model_steps else ""
    lines += ["", f"_{done} adım tamamlandı{extra}"
              + (f", {skipped} atlandı" if skipped else "") + "_"]
    journal.append("system",
                   f"Plan çalıştırıldı: {len(steps)} adım "
                   f"({done} ok, {skipped} atla)",
                   data={"project_id": project_id, "kind": "plan"})
    return {"reply": "\n".join(lines), "backend": "orkestrator",
            "plan": {"steps": len(steps), "done": done,
                     "skipped": skipped, "model_steps": model_steps}}


def _h_slash_info(cmd, arg, project_id):
    """Bilgi/ayar komutları: /guven.. /pano."""
    if cmd == "/guven":
        # PLAN-3.0 3.2 — oturum güveni: bu süreç boyu write_local +
        # normal konum onaysız geçer. Restart'ta sıfırlanır.
        from marjio.core import approval_patterns as _ap
        cur = _ap.session_trust()
        arg_l = arg.strip().lower()
        if arg_l in ("ac", "aç", "on", "1", "acik", "açık"):
            _ap.set_session_trust(True)
            try:
                journal.append("autonomy", "Oturum güveni açıldı "
                               "(/guven ac)", actor="user")
            except Exception:
                pass
            return {"reply": "🛡 Oturum güveni AÇIK — bu sohbet "
                             "oturumunda dosya yazma/düzenleme "
                             "(normal konum) onaysız geçecek. "
                             "Silme, komut ve sistem işlemleri "
                             "her zaman onay ister. Kapatmak için "
                             "`/guven kapat` yaz.",
                    "backend": "arac"}
        if arg_l in ("kapat", "off", "0", "kapa"):
            _ap.set_session_trust(False)
            try:
                journal.append("autonomy", "Oturum güveni kapatıldı "
                               "(/guven kapat)", actor="user")
            except Exception:
                pass
            return {"reply": "🛡 Oturum güveni KAPALI — onaylar "
                             "yeniden sorulacak.",
                    "backend": "arac"}
        if arg:
            return _slash_usage("`/guven` — durum | `/guven ac` | "
                         "`/guven kapat`")
        if cur:
            return {"reply": "🛡 Oturum güveni şu an AÇIK "
                             "(bu oturumda write_local onaysız).",
                    "backend": "arac"}
        return {"reply": "🛡 Oturum güveni KAPALI. Açmak için "
                         "`/guven ac` yaz — yalnızca bu oturumda "
                         "geçerli, restart'ta sıfırlanır.",
                "backend": "arac"}
    if cmd == "/model":
        return _switch_model(arg)
    if cmd == "/sor":
        return _ask_model(arg)
    if cmd == "/ozet":
        return _brief_reply()
    if cmd == "/rapor":
        try:
            days = int(arg.strip()) if arg.strip() else 7
        except ValueError:
            days = 7
        return _report_reply(days)
    if cmd == "/hafta":
        return _weekly_report()
    if cmd == "/hatirlat":
        return _hatirlat_command(arg)
    if cmd == "/hatirla":
        if not arg:
            return _slash_usage("`/hatirla <kalıcı tercih/bilgi>` — örn: "
                         "`/hatirla Türkçe raporları kısa tut` veya "
                         "`/hatirla onay istemeden küçük dosya düzeltmeleri yap`")
        rec = persona.learn("user", "tercih", arg[:300])
        return {"reply": "Not aldım — bundan sonra kalıcı olarak "
                         f"uygulanacak: {arg[:140]}",
                "backend": "arac"}
    if cmd == "/ruh":
        return _ruh_command(arg)
    if cmd == "/karakter":
        return _karakter_command(arg)
    if cmd == "/plan":
        if not arg:
            return _slash_usage("`/plan <çok adımlı istek>` — örn: "
                         "`/plan C:\\proje\\a.txt oku, sonra b.txt yaz ve "
                         "son olarak klasörü listele`")
        out = _run_plan(arg, None, force=True)
        if out is None:
            return {"reply": "Bu istek planlanabilir adımlara "
                             "çözülemedi — tek tek yazmayı dene.",
                    "backend": "arac"}
        return out
    if cmd == "/checkpoint":
        return _checkpoint_reply(arg)
    if cmd == "/wt":
        return _wt_reply(arg, project_id)
    if cmd == "/dod":
        return _dod_reply(arg, project_id)
    if cmd == "/iyilestir":
        return _iyilestir_command(arg, project_id)
    if cmd == "/test":
        # Proje kökünde pytest — run_command politika kapısından geçer
        root = "."
        if project_id:
            p = workspaces.get(project_id)
            if p:
                root = p["root_path"]
        return _slash_run(tool="run_command",
                   command="python -m pytest -q", cwd=root)
    if cmd == "/modeller":
        return _list_models_reply()
    if cmd == "/pano":
        items = _clipboard.history(10)
        if not items:
            return {"reply": "Pano geçmişi boş — kopyaladıkça burada birikir.",
                    "backend": "pano"}
        lines = [f"📋 Son kopyalananlar ({len(items)}):"]
        for i, it in enumerate(items, 1):
            t = it["text"].replace("\n", " ")[:80]
            lines.append(f"{i}. {t}")
        return {"reply": "\n".join(lines), "backend": "pano"}
    if cmd == "/otonom":
        # Otonom ajan (smolagents + ToolLayer) — arka plan işi;
        # durum /isler veya /api/jobs üzerinden izlenir.
        if not arg:
            return _slash_usage(
                "`/otonom <görev>` — örn: `/otonom README'yi incele "
                "ve TODO.md oluştur` (arka planda çalışır, "
                "`/isler` ile izle)")
        root = ""
        if project_id:
            p = workspaces.get(project_id)
            if p:
                root = str(p.get("root_path") or "")
        try:
            from marjio.core import autonomous, jobs
            jid = jobs.start("autonomous", arg[:120], autonomous.run,
                             arg, root=root)
        except Exception as e:  # noqa: BLE001
            return {"reply": f"Otonom ajan başlatılamadı: {e}",
                    "backend": "arac"}
        journal.append("system", "Otonom görev (slash)",
                       data={"jid": jid, "task": arg[:200]})
        return {"reply": f"🤖 Otonom ajan görevi başladı (`{jid}`) — "
                         "arka planda adım adım çalışacak. Durum: "
                         "`/isler` veya `/api/jobs`.",
                "backend": "arac", "job_id": jid}
    return None


def _h_slash_fs_media(cmd, arg, project_id):
    """Dosya/sistem/medya komutları: /oku.. /yazim."""
    if cmd == "/oku":
        if not arg:
            return _slash_usage("`/oku <yol>` — örn: `/oku C:\\proje\\not.txt`")
        path, _ = _split_first_arg(arg)
        return _slash_run(tool="read_file", path=path)
    if cmd == "/yaz":
        if not arg:
            return _slash_usage("`/yaz <yol> <içerik>` — örn: `/yaz C:\\proje\\not.txt Merhaba`")
        path, content = _split_first_arg(arg)
        if not content:
            return _slash_usage("İçerik eksik. Örnek: `/yaz C:\\proje\\not.txt Merhaba dunya`\n"
                         "Boşluklu yol için tırnak kullanın: `/yaz \"C:\\Belgelerim\\not.txt\" içerik`")
        return _slash_run(tool="write_file", path=path, content=content)
    if cmd == "/ls":
        return _slash_run(tool="list_dir", path=_split_first_arg(arg)[0] or ".")
    if cmd == "/calistir":
        if not arg:
            return _slash_usage("`/calistir <komut>` — örn: `/calistir dir C:\\proje`")
        return _slash_run(tool="run_command", command=arg)
    if cmd in ("/site", "/web", "/link"):
        if not arg:
            return _slash_usage("`/site <url>` — örn: `/site https://example.com`")
        url, _ = _split_first_arg(arg)
        return _slash_run(tool="fetch_url", url=url)
    if cmd == "/ara":
        if not arg:
            return _slash_usage("`/ara <desen> [yol]` — örn: `/ara *.py C:\\JarvisCore\\src`")
        sub = arg.rsplit(None, 1)
        if len(sub) == 2 and any(c in sub[1] for c in ("\\", ":", "/")):
            return _slash_run(tool="search_files", path=sub[1], pattern=sub[0])
        return _slash_run(tool="search_files", path=".", pattern=arg)
    if cmd == "/konus":
        if not arg:
            return _slash_usage("`/konus <metin>` — örn: `/konus Merhaba dunya`")
        out = str(Path(r"E:\JarvisCoreModels\out")
                  / f"tts_{int(time.time())}.wav")
        res = media.synthesize(arg, out_path=out, voice=_tts_voice())
        journal.append("media", f"TTS komutu: {len(arg)} krk",
                       data={"ok": res.get("ok"), "out": out})
        if not res.get("ok"):
            return {"reply": f"Ses sentezi başarısız: {res.get('error')}",
                    "backend": "medya"}
        return {"reply": f"🔊 Ses üretildi: `{res.get('path')}` "
                         f"({res.get('bytes', 0)//1024} KB)",
                "backend": "medya",
                "artifacts": [{"type": "audio", "path": res.get("path")}]}
    if cmd == "/dinle":
        if not arg:
            return _slash_usage("`/dinle <ses-dosyası>` — örn: `/dinle C:\\kayit.wav`")
        path, _ = _split_first_arg(arg)
        if not Path(path).exists():
            return {"reply": f"Dosya bulunamadı: `{path}`", "backend": "medya"}
        res = media.transcribe(path, language=_stt_lang())
        journal.append("media", f"STT komutu: {Path(path).name}",
                       data={"ok": res.get("ok")})
        if not res.get("ok"):
            return {"reply": f"Transkripsiyon başarısız: {res.get('error')}",
                    "backend": "medya"}
        return {"reply": f"🎙️ **{res.get('language','?')}** "
                         f"({res.get('duration','?')} sn):\n\n"
                         f"{res.get('text','')}",
                "backend": "medya"}
    if cmd == "/seri":
        from marjio.core import series as _sr  # noqa: PLC0415
        if not arg:
            ss = _sr.list_series()
            if not ss:
                return {"reply": "Kayıtlı medya serisi yok. "
                        "`/seri <ad> | <karakter tarifi>` ile "
                        "oluştur — örn: `/seri ayse | young woman, "
                        "long dark hair, red coat, black boots`",
                        "backend": "medya"}
            lines = ["**Medya serileri** (karakter kilidi)"]
            for s in ss:
                lines.append(f"- **{s['name']}** (`{s['id']}`) — "
                             f"{str(s.get('character') or '')[:90]}")
            lines.append("\nKullanım: `ayse serisi: sokakta yürüyor` "
                         "veya `/video ayse serisi: ...` — tarif her "
                         "üretime otomatik eklenir.")
            return {"reply": "\n".join(lines), "backend": "medya"}
        if "|" in arg:
            name, ch = arg.split("|", 1)
            rec = _sr.create(name.strip(), ch.strip())
            journal.append("media",
                           f"Medya serisi kaydedildi: {rec['name']}",
                           data={"series_id": rec["id"]})
            return {"reply": f"✅ Seri **{rec['name']}** kaydedildi "
                    f"(`{rec['id']}`). Bundan sonra `'{rec['name']} "
                    "serisi: <sahne>'` yazınca karakter tarifi "
                    "otomatik prompt'a eklenir.",
                    "backend": "medya"}
        name = arg.strip().split()[0] if arg.strip() else ""
        s = _sr.resolve(name)
        if s and (len(arg.strip().split()) == 1
                  or arg.strip().lower().endswith(" sil")):
            if "sil" in arg.lower() or len(arg.strip().split()) == 1:
                if "sil" not in arg.lower():
                    return {"reply": f"**{s['name']}** — "
                            f"{str(s.get('character') or '')[:200]}\n\n"
                            "Silmek için: `/seri " + s["name"]
                            + " sil`", "backend": "medya"}
                _sr.delete(s["id"])
                return {"reply": f"🗑️ **{s['name']}** serisi silindi.",
                        "backend": "medya"}
        return _slash_usage(
            "`/seri` listele · `/seri <ad> | <karakter tarifi>` "
            "kaydet · `/seri <ad> sil` sil")
    if cmd == "/video":
        if not arg:
            return _slash_usage("`/video <prompt>` — örn: `/video bir kedi masada oturuyor`")
        st = media.status()
        if not (st.get("video") or {}).get("ready"):
            return {"reply": "Video modeli henüz hazır değil "
                             "(Wan2.2 iniyor). `/api/media/status` ile bakın.",
                    "backend": "medya"}
        gate = _gpu_busy_reply(force="zorla" in arg.lower())
        if gate:
            return gate
        from marjio.core import series as _sr_v  # noqa: PLC0415
        _vprompt, _vsid = _sr_v.extract(arg)
        res = media.generate_video(_vprompt, series=_vsid or None)
        if not res.get("ok"):
            return {"reply": f"Video başlatılamadı: {res.get('error')}",
                    "backend": "medya"}
        journal.append("media", f"Video komutu: {arg[:80]}",
                       data={"job_id": res.get("job_id")})
        warn = (f"\n\n⚠️ {res['warning']}" if res.get("warning") else "")
        return {"reply": f"🎬 Video üretimi başlatıldı (iş: "
                         f"`{res.get('job_id')}`). Durum: "
                         f"`/api/media/video/{res.get('job_id')}` — "
                         "birkaç dakika sürebilir." + warn,
                "backend": "medya",
                "artifacts": [{"type": "video_job",
                               "job_id": res.get("job_id")}]}
    if cmd == "/resim":
        if not arg:
            return _slash_usage("`/resim <prompt>` — metinden görsel üret "
                         "(Z-Image-Turbo). Ör: `/resim neon şehir, "
                         "siberpunk tarzı`")
        if not (media.status().get("image") or {}).get("ready"):
            return {"reply": "Görsel modeli hazır değil — Z-Image-Turbo "
                             "dosyaları veya ComfyUI eksik.",
                    "backend": "medya"}
        gate = _gpu_busy_reply(force="zorla" in arg.lower())
        if gate:
            return gate
        from marjio.core import series as _sr_i  # noqa: PLC0415
        _iprompt, _isid = _sr_i.extract(arg)
        prompt, count = media.parse_batch(_iprompt)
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
        journal.append("media", f"Görsel komutu: {arg[:80]}",
                       data={"job_ids": [j.get("job_id")
                                        for j in jobs_out],
                             "count": len(jobs_out)})
        ids = "`, `".join(j.get("job_id") for j in jobs_out)
        return {"reply": f"🖼️ {len(jobs_out)} görsel işi başlatıldı "
                         f"(iş: `{ids}`). Durum: `/api/media/jobs` "
                         "— birkaç dakika sürebilir.",
                "backend": "medya",
                "artifacts": [{"type": "image_job",
                               "job_id": j.get("job_id")}
                              for j in jobs_out]}
    if cmd == "/yazim":
        if not arg:
            return _slash_usage("`/yazim <metin>` — Türkçe yazım denetimi: "
                         "olası hataları ve önerilen düzeltmeyi "
                         "listeler (metni değiştirmez).")
        return _dispatch_intent({"tool": "spellcheck", "text": arg})
    return None


def _h_slash_flow(cmd, arg, project_id):
    """Akış komutları: /arastir.. /surum (/neden _tool_reply'de kalır)."""
    if cmd in ("/arastir", "/arastirma", "/research",
               "/araştır", "/araştırma"):
        return _SLASH_EXIT  # araştırma modu normal akışta yakalanır (Faz 18)
    if cmd in ("/plan-duzelt", "/plan-düzelt", "/planduzelt"):
        if not arg:
            return _slash_usage("`/plan-duzelt <ne değişsin>` — bekleyen "
                         "swarm planını revize eder (örn: "
                         "`/plan-duzelt 2. adımı testle değiştir`). "
                         "Önce `/bol` çalıştırılmış olmalı.")
        return _swarm_revise(arg)
    if cmd in ("/bol", "/parcala", "/parçala", "/swarm"):
        if not arg:
            return _slash_usage("`/bol <görev>` — görevi planlayıcı alt "
                         "görevlere böler, her birini ayrı ajana "
                         "sırayla yaptırır ve sentezler. Ör: "
                         "`/bol C:\\proje için README + testler + "
                         "CI dosyası hazırla`")
        return _run_swarm(arg, project_id=project_id)
    if cmd in ("/isler", "/jobs", "/gorevler"):
        from marjio.core import jobs as _jobs
        items = _jobs.list_jobs(12)
        if not items:
            return {"reply": "Arka plan işi yok — kuyruk temiz.",
                    "backend": "arac"}
        lines = []
        for j in items:
            dur = ""
            t0, t1 = j.get("ts_start"), j.get("ts_end")
            if t0 and t1:
                dur = f" · {t1 - t0:.0f}sn"
            lines.append(f"• `{j.get('id')}` {j.get('kind','?')} — "
                         f"**{j.get('status','?')}**{dur}"
                         + (f" — {str(j.get('detail') or '')[:80]}"
                            if j.get("detail") else ""))
        return {"reply": "⚙️ Son işler:\n" + "\n".join(lines),
                "backend": "arac"}
    if cmd in ("/mcp", "/mcp-durum"):
        svs = _mcp.status()
        if not svs:
            return {"reply": "Kayıtlı MCP sunucusu yok — "
                             "Yetenekler → MCP'den ekleyebilirsin.",
                    "backend": "arac"}
        lines = []
        for s in svs:
            st = ("🟢 bağlı" if s.get("connected")
                  else "🟡 açık ama bağlı değil" if s.get("enabled")
                  else "⚪ kapalı")
            p = s.get("probe") or {}
            if p and not p.get("ok") and s.get("enabled"):
                st += f" (⚠ {str(p.get('error') or '')[:50]})"
            lines.append(f"• **{s.get('name') or s.get('id')}** — {st}"
                         f" · {s.get('tools', 0)} araç")
        return {"reply": "🔌 MCP sunucuları:\n" + "\n".join(lines),
                "backend": "arac"}
    if cmd in ("/surum", "/version", "/v"):
        from marjio import __version__ as _ver
        return {"reply": f"Marjio **v{_ver}**", "backend": "arac"}
    return None
