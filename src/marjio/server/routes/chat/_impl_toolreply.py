"""Slash-komut dispatch + araç/sonuç yanıtları — _impl.py'den ayrıldı.

Aynı tembel-bağlama deseni: app global'leri `_srv` üzerinden import
anında kopyalanır, store'lar sonda AppObjectProxy ile geç bağlanır.
Kardeş modül isimleri doğrudan import edilir; `_chat_impl` çağrısı
`_srv` üzerinden çözülür — döngüsel import yok.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from marjio.server import app as _srv

for _n in ('Action', 'ActionType', 'ChatIn', 'MAX_TOOL_ROUNDS', 'ToolCallIn', '_PENDING_LOCK', '_TOOL_MAP', '_active_model', '_activity', '_activity_done', '_approve_pending', '_brief_reply', '_checkpoint_reply', '_clipboard', '_create_project', '_extract_video_frames', '_get_active_id', '_gpu_busy_reply', '_list_models_reply', '_load_args', '_load_session_history', '_mcp', '_mode_enum', '_model_fit_warning', '_model_status_reply', '_ollama_model_name', '_pending_save', '_pending_tools', '_proactive_context', '_reject_pending', '_report_reply', '_research_query', '_weekly_report', '_stt_lang', '_switch_model', '_temporal_recall', '_tools_mod', '_tts_voice', '_video_intent_path', '_vision_args', '_watchfolders', '_wt_reply', '_dod_reply', 'agentruns', 'app', 'compress_agent_messages', 'conversations', 'counterpredict', 'customtools', 'devam_note', 'engine', 'errordetect', 'intent_graph', 'journal', 'llm', 'media', 'memory', 'model_messages', 'models', 'norm_special', 'normalize_path', 'ollama', 'persona', 'planner', 'procedures', 'reminders', 'rule_intent', 'run_agent', 'settings', 'skillpacks', 'special_label', 'special_names', 'tools', 'verify_claims', 'workspaces'):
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
    _run_swarm, _swarm_execute, _swarm_pending_drop,
    _swarm_pending_take, _swarm_revise,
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
• `/mcp` — MCP sunucularının bağlantı/araç durumunu göster.
• `/surum` — uygulama sürümünü göster.
• `/neden` — son turun karar izini göster (rota, bağlam, araçlar,
  sağlık skoru). `/why` aynı işi yapar.
• `/karakter` — karakter seviyesi: XP, form, açılan yetenekler ve
  'neden bu seviyedesin' dökümü (Toz→Çırak→Usta→Mimar→Efsane).

Yetki: her komut önce politika motorundan geçer. Riskli eylemler
(sistem klasörü, korumalı proje, silme, kurulum vb.) önce onay ister;
finansal hedefler her zaman engellenir. Mod: Yasak / Kısıtlı / Serbest."""

# Kanonik slash-komut listesi — /api/capabilities ve UI buradan beslenir.
# _tool_reply'deki handler'larla senkron tut.
SLASH_COMMANDS = [
    "/yardim", "/help", "/onay", "/onay-tum", "/onay-tumu",
    "/onayla", "/reddet", "/approve", "/approve-all", "/deny",
    "/model", "/modeller", "/derin",
    "/ozet", "/rapor", "/hafta", "/plan",
    "/hatirlat", "/hatirla", "/ruh", "/checkpoint", "/wt", "/dod",
    "/test",
    "/oku", "/yaz", "/ls", "/calistir", "/ara",
    "/konus", "/dinle", "/video", "/resim", "/yazim",
    "/site", "/web", "/link", "/pano",
    "/arastir", "/arastirma", "/araştır", "/araştırma", "/research",
    "/bol", "/parcala", "/parçala", "/swarm", "/ajan",
    "/plan-duzelt", "/plan-düzelt", "/planduzelt",
    "/isler", "/jobs", "/gorevler", "/mcp", "/mcp-durum",
    "/surum", "/version", "/v", "/guven", "/neden", "/why",
    "/karakter",
]

# 2.3.5 — modelin uydurduğu slash komutlarını temizleyen bekçi.
# Backtick içindeki `/xyz` kalıpları yalnızca bilinen listedeyse
# kalır; aksi halde backtick'siz düz metne çevrilir ("/sistem_detalari"
# vakası — komut yok ama model önerdi).
_SLASH_KNOWN = frozenset(c.lower() for c in SLASH_COMMANDS)
_SLASH_RE = re.compile(r"`(/[a-zçğıöşüâ_-]+)`")


def _sanitize_slash(text: str) -> str:
    def _rep(m: "re.Match") -> str:
        tok = m.group(1).lower()
        return m.group(0) if tok in _SLASH_KNOWN else tok
    return _SLASH_RE.sub(_rep, text)

def _tool_reply(msg: str, project_id: str | None = None,
                conv_resolver=None):
    """'/komut' önekli mesajları araç katmanına yönlendirir."""
    global _pending_tools
    low = msg.strip().lower()

    if low in ("/yardim", "/help", "yardim", "help", "?"):
        return {"reply": _HELP_TEXT, "backend": "arac"}

    # Swarm plan onayı — bekleyen plan varsa /onay veya /reddet
    # planı çözer (tek-seferlik /onay-tum araç onaylarına gider).
    if low in ("/onay", "/approve", "/onayla", "onay"):
        pend = _swarm_pending_take()
        if pend is not None:
            return _swarm_execute(pend["task"], pend["subs"],
                                  pend["conv_id"], pend["project_id"])
        return {"reply": _approve_pending(), "backend": "arac"}
    if low in ("/onay-tum", "/onay-tumu", "/approve-all"):
        return {"reply": _approve_pending(), "backend": "arac"}
    if low in ("/reddet", "/deny", "reddet"):
        if _swarm_pending_drop():
            return {"reply": "🧩 Plan iptal edildi — alt görevler "
                             "çalıştırılmadı.", "backend": "arac"}
        return {"reply": _reject_pending(), "backend": "arac"}

    parts = msg.strip().split(None, 1)
    cmd = parts[0].lower() if parts else ""
    arg = parts[1] if len(parts) > 1 else ""

    def run(**kw):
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

    def usage(text: str):
        return {"reply": f"Kullanım hatası: {text}\n\n{_HELP_TEXT}",
                "backend": "arac"}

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
            return usage("`/guven` — durum | `/guven ac` | "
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
            return usage("`/hatirla <kalıcı tercih/bilgi>` — örn: "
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
            return usage("`/plan <çok adımlı istek>` — örn: "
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
    if cmd == "/test":
        # Proje kökünde pytest — run_command politika kapısından geçer
        root = "."
        if project_id:
            p = workspaces.get(project_id)
            if p:
                root = p["root_path"]
        return run(tool="run_command",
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
    if cmd == "/oku":
        if not arg:
            return usage("`/oku <yol>` — örn: `/oku C:\\proje\\not.txt`")
        path, _ = _split_first_arg(arg)
        return run(tool="read_file", path=path)
    if cmd == "/yaz":
        if not arg:
            return usage("`/yaz <yol> <içerik>` — örn: `/yaz C:\\proje\\not.txt Merhaba`")
        path, content = _split_first_arg(arg)
        if not content:
            return usage("İçerik eksik. Örnek: `/yaz C:\\proje\\not.txt Merhaba dunya`\n"
                         "Boşluklu yol için tırnak kullanın: `/yaz \"C:\\Belgelerim\\not.txt\" içerik`")
        return run(tool="write_file", path=path, content=content)
    if cmd == "/ls":
        return run(tool="list_dir", path=_split_first_arg(arg)[0] or ".")
    if cmd == "/calistir":
        if not arg:
            return usage("`/calistir <komut>` — örn: `/calistir dir C:\\proje`")
        return run(tool="run_command", command=arg)
    if cmd in ("/site", "/web", "/link"):
        if not arg:
            return usage("`/site <url>` — örn: `/site https://example.com`")
        url, _ = _split_first_arg(arg)
        return run(tool="fetch_url", url=url)
    if cmd == "/ara":
        if not arg:
            return usage("`/ara <desen> [yol]` — örn: `/ara *.py C:\\JarvisCore\\src`")
        sub = arg.rsplit(None, 1)
        if len(sub) == 2 and any(c in sub[1] for c in ("\\", ":", "/")):
            return run(tool="search_files", path=sub[1], pattern=sub[0])
        return run(tool="search_files", path=".", pattern=arg)
    if cmd == "/konus":
        if not arg:
            return usage("`/konus <metin>` — örn: `/konus Merhaba dunya`")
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
            return usage("`/dinle <ses-dosyası>` — örn: `/dinle C:\\kayit.wav`")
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
    if cmd == "/video":
        if not arg:
            return usage("`/video <prompt>` — örn: `/video bir kedi masada oturuyor`")
        st = media.status()
        if not (st.get("video") or {}).get("ready"):
            return {"reply": "Video modeli henüz hazır değil "
                             "(Wan2.2 iniyor). `/api/media/status` ile bakın.",
                    "backend": "medya"}
        gate = _gpu_busy_reply(force="zorla" in arg.lower())
        if gate:
            return gate
        res = media.generate_video(arg)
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
            return usage("`/resim <prompt>` — metinden görsel üret "
                         "(Z-Image-Turbo). Ör: `/resim neon şehir, "
                         "siberpunk tarzı`")
        if not (media.status().get("image") or {}).get("ready"):
            return {"reply": "Görsel modeli hazır değil — Z-Image-Turbo "
                             "dosyaları veya ComfyUI eksik.",
                    "backend": "medya"}
        gate = _gpu_busy_reply(force="zorla" in arg.lower())
        if gate:
            return gate
        res = media.generate_image(arg)
        if not res.get("ok"):
            return {"reply": f"Görsel başlatılamadı: {res.get('error')}",
                    "backend": "medya"}
        journal.append("media", f"Görsel komutu: {arg[:80]}",
                       data={"job_id": res.get("job_id")})
        return {"reply": f"🖼️ Görsel üretimi başlatıldı (iş: "
                         f"`{res.get('job_id')}`). Durum: "
                         f"`/api/media/jobs` — birkaç dakika sürebilir.",
                "backend": "medya",
                "artifacts": [{"type": "image_job",
                               "job_id": res.get("job_id")}]}
    if cmd == "/yazim":
        if not arg:
            return usage("`/yazim <metin>` — Türkçe yazım denetimi: "
                         "olası hataları ve önerilen düzeltmeyi "
                         "listeler (metni değiştirmez).")
        return _dispatch_intent({"tool": "spellcheck", "text": arg})
    if cmd in ("/arastir", "/arastirma", "/research",
               "/araştır", "/araştırma"):
        return None  # araştırma modu normal akışta yakalanır (Faz 18)
    if cmd in ("/plan-duzelt", "/plan-düzelt", "/planduzelt"):
        if not arg:
            return usage("`/plan-duzelt <ne değişsin>` — bekleyen "
                         "swarm planını revize eder (örn: "
                         "`/plan-duzelt 2. adımı testle değiştir`). "
                         "Önce `/bol` çalıştırılmış olmalı.")
        return _swarm_revise(arg)
    if cmd in ("/bol", "/parcala", "/parçala", "/swarm"):
        if not arg:
            return usage("`/bol <görev>` — görevi planlayıcı alt "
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
    if cmd in ("/neden", "/why"):
        # PLAN-3.0 Faz 4.2 — son turun karar izi (tembel conv çözümü:
        # yalnızca bu komutta konuşma oluşturulur/okunur).
        cid = conv_resolver() if conv_resolver else None
        return _why_reply(cid, arg)
    if cmd.startswith("/"):
        return {"reply": f"Bilinmeyen komut: {cmd}. `/yardim` yazın.", "backend": "arac"}
    return None

def _why_reply(conv_id: str | None, arg: str = "") -> dict:
    """PLAN-3.0 Faz 4.2 — son turun karar izini Türkçe açıklar.

    Kaynak: konuşmaya yazılan asistan mesajının `meta.trace`/`health`/
    `tools`/`report` alanları (Faz 4.1). Eski turlarda trace yoksa
    mevcut meta alanlarından yeniden kurulur; hiç meta yoksa dürüst
    "kayıt yok" cevabı döner.
    """
    if not conv_id:
        return {"reply": "Bu istek bir konuşmaya bağlı değil — "
                         "sohbet içinde `/neden` yaz.",
                "backend": "arac"}
    conv = conversations.get(conv_id) or {}
    msgs = conv.get("messages") or []
    last_a = next((m for m in reversed(msgs)
                   if m.get("role") == "assistant"), None)
    if last_a is None:
        return {"reply": "Bu sohbette henüz asistan yanıtı yok — "
                         "önce bir soru sor, sonra `/neden` yaz.",
                "backend": "arac"}
    meta = last_a.get("meta") or {}
    tr = meta.get("trace") or {}
    h = meta.get("health") or {}
    tools_used = meta.get("tools") or tr.get("tools") or []
    steps = meta.get("steps") or []
    report = meta.get("report") or {}
    sources = meta.get("sources") or []

    lines = ["🧭 **Son turun karar izi**"]
    # Kullanıcının sorusu — bağlam için ilk 90 karakter
    last_u = next((m.get("content", "") for m in reversed(msgs)
                   if m.get("role") == "user"), "")
    if last_u:
        lines.append(f"• Soru: _{last_u[:90].strip()}_")
    # Rota / niyet
    route = tr.get("route") or meta.get("backend") or "?"
    intent = tr.get("intent")
    rline = f"• Rota: `{route}`"
    if intent:
        rline += f" (kural niyeti: `{intent}`)"
    if tr.get("model"):
        rline += f" · model: {tr['model']}"
    if tr.get("mode"):
        rline += f" · mod: {tr['mode']}"
    lines.append(rline)
    # Bağlam
    ctx_bits = []
    if tr.get("memories") or meta.get("memories"):
        ctx_bits.append(f"{tr.get('memories') or len(meta.get('memories') or [])} anı")
    if sources:
        ctx_bits.append(f"{len(sources)} kaynak")
    if tr.get("ctx_used") and tr.get("ctx_limit"):
        ctx_bits.append(f"ctx %{round(100 * tr['ctx_used'] / max(1, tr['ctx_limit']))}")
    if ctx_bits:
        lines.append("• Bağlam: " + ", ".join(ctx_bits))
    # Araçlar / adımlar
    if tools_used:
        uniq = list(dict.fromkeys(tools_used))[:8]
        lines.append(f"• Araçlar: {', '.join(f'`{t}`' for t in uniq)}"
                     + (f" · {len(steps)} adım" if steps else ""))
    if report and report.get("text"):
        lines.append(f"• Sonuç: {report['text']}")
    # Sağlık
    lvl = h.get("level")
    if lvl and lvl != "ok":
        icon = {"warn": "🟡", "bad": "🔴"}.get(lvl, "🟡")
        why = "; ".join(h.get("reasons") or [])
        lines.append(f"• Sağlık: {icon} %{h.get('score', 0)}"
                     + (f" — {why}" if why else ""))
    elif h.get("score") is not None:
        lines.append(f"• Sağlık: 🟢 %{h.get('score', 100)}")
    if meta.get("run_id"):
        lines.append(f"• Çalışma kaydı: `{meta['run_id']}` "
                     "(Ajan Çalışmaları bölümünde zaman çizelgesi var)")
    if tr.get("unparsed_tool_blocks"):
        lines.append(f"• ⚠ {tr['unparsed_tool_blocks']} parse edilemeyen "
                     "araç bloğu vardı (journal'da ham hali durur)")
    if len(lines) == 1:
        lines.append("• Kayıtlı ayrıntı yok — bu tur deterministik "
                     "bir komutla cevaplanmış olabilir.")
    if arg.strip():
        lines.append(f"\n_/{arg.strip()} notu:_ detay istendi ama "
                     "`/neden` şu an karar izini gösterir; serbest "
                     "soru için normal sohbete yaz._")
    return {"reply": "\n".join(lines), "backend": "arac"}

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

