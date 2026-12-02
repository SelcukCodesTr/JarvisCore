"""_chat_impl bağlam kurulumu — proje/geçmiş/bellek/runtime_ctx/messages.

Faz C5: _impl.py'den ayrıldı. build_context() sohbet turunun saf
veri inşası bölümünü tek fonksiyonda toplar: konuşma geçmişi,
proje kuralları/hafızası, vektör+profil+karakter bağlamı, çalışma
zamanı gerçekleri (model/donanım/oturum) ve son model_messages()
çağrısı. Yan etkiler (conversations.set_summary, journal,
memory.remember) burada kalır — davranış _impl.py'dekiyle birebir.

App store'larına erişim _srv üzerinden tembel bağlanır (test
monkeypatch'leri `srv.*` üzerinden çalışmaya devam eder).
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from marjio.core.hardware_probe import HardwareProbe
from marjio.server._app_proxy import ImplObjectProxy as _ImplObjectProxy

# Tüm paylaşılan isimler çağrı anında çözülür: önce _impl global'i
# (testler `_impl.<ad>` patch'ler), yoksa app modülü (`srv.<ad>`
# monkeypatch'leri). Import-anı kopyası YOK — proxy'ler geç bağlanır.
for _n in ('_compress_history', '_eff_ctx_limit', '_est_tokens',
           '_load_session_history', '_mcp', '_proactive_context',
           '_tool_health_note',
           '_project_rules', '_resolve_conv_id', 'conversations',
           'counterpredict', 'customtools', 'devam_note', 'engine',
           'intent_graph', 'journal', 'memory', 'model_messages',
           'persona', 'procedures', 'settings', 'skillpacks',
           'testwatch', 'workspaces'):
    globals()[_n] = _ImplObjectProxy(_n)


def build_context(body, active, prep_note: str = "") -> dict[str, Any]:
    """Tur bağlamını kurar; _chat_impl'in geri kalanına veri verir.

    Dönen anahtarlar:
      messages            — modele gidecek tam mesaj listesi
      proj_root           — proje kökü (testwatch/verify_claims için)
      _mem_used           — kullanılan vektör anıları (trace için)
      collected_sources   — dispatch'in doldurduğu kaynak listesi
      used_tools          — çağrılan araç adları
      agent_artifacts     — araçların ürettiği artefaktlar
    """
    proj_name = None
    proj_root = None
    history: list[dict[str, str]] = []
    mem_ctx = ""
    # İzole alt-ajan turları (swarm/team) sohbet geçmişi GÖRMEZ —
    # alt görev prompt'u kendi kendine yeterlidir; geçmişi yüklemek
    # hem alakasız bağlam hem de her alt görevde compress-probe
    # maliyeti demekti. Proje kuralları/hafıza notları korunur.
    _isolated = str(getattr(body, "run_kind", "") or "") in (
        "swarm", "team")
    if body.project_id:
        p = workspaces.get(body.project_id)
        if p:
            proj_name = p["name"]
            proj_root = p.get("root_path")
        # Proje kuralları (AGENTS.md/CLAUDE.md/.marjio/rules.md)
        # — model her turda görür
        rules = _project_rules(proj_root)
        if rules:
            mem_ctx = ("[Proje kuralları]\n" + rules
                       + ("\n" + mem_ctx if mem_ctx else ""))
        # Proje hafızasından son konuşma notlarını geçmişe çevir
        for e in ([] if _isolated else reversed(
                memory.recall(body.project_id, limit=8))):
            c = e.get("content", "")
            if c.startswith("Kullanıcı:") and "\nMarjio:" in c:
                u, a = c.split("\nMarjio:", 1)
                history.append({"role": "user",
                                "content": u.replace("Kullanıcı:", "", 1).strip()})
                history.append({"role": "assistant", "content": a.strip()})
        # Karar/tercih kayıtları — FAZ 2 devamı: sorguyla anlamsal
        # eşleşenler + her zaman en yeni 1 kayıt (süregelen kural
        # niteliğinde olabilir). Eskiden son 5'i sorgusuz basılıyordu
        # ve mem_ctx'i EZİYORDU (AGENTS.md kuralları siliniyordu).
        notes: list[str] = []
        try:
            from marjio.core import vectormem as _vm  # noqa: PLC0415
            _dhits = _vm.search(
                body.message, k=6, kind="decision",
                project_id=body.project_id)
            notes = [h["text"][:200] for h in _vm.relevant_hits(
                _dhits, body.message, max_hits=4)]
        except Exception:  # noqa: BLE001 — vektör katmanı opsiyonel
            notes = []
        if not notes:
            # embedder/indeks yoksa eski davranışa yakın fallback —
            # gürültü kayıtlar (pytest fixture'ı, ölü proje kökü)
            # buradan da elenir. Vektör importu da başarısızsa
            # filtresiz eski davranışa düşülür.
            try:
                from marjio.core import vectormem as _vmf  # noqa: PLC0415
                notes = [e["content"][:200] for e in memory.recall(
                    body.project_id, kind="decision", limit=8)
                    if not _vmf.is_noise_entry(
                        str(e.get("kind") or ""),
                        str(e.get("content") or ""),
                        str(e.get("project_id") or ""))][:2]
            except Exception:  # noqa: BLE001
                notes = [e["content"][:200] for e in memory.recall(
                    body.project_id, kind="decision", limit=8)][:2]
        else:
            _latest_l = [e for e in memory.recall(
                body.project_id, kind="decision", limit=8)
                if not _vm.is_noise_entry(
                    str(e.get("kind") or ""),
                    str(e.get("content") or ""),
                    str(e.get("project_id") or ""))]
            _latest = _latest_l[:1]
            if _latest and _latest[0]["content"][:200] not in notes:
                notes = (notes[:3]
                         + [_latest[0]["content"][:200]])
        if notes:
            mem_ctx = ((mem_ctx + "\n") if mem_ctx else "") \
                + "\n".join(f"- {n}" for n in notes)
    else:
        # Sohbet oturumu varsa onun geçmişi; yoksa varsayılan konuşmanın
        # (id'siz mesajlar tek sohbette toplanır — aksi halde her mesaj
        # ayrı konuşma açar ve model bağlamı kopar).
        conv_id = _resolve_conv_id(body)
        _prev_sum = ""
        if conv_id and not _isolated:
            history = conversations.history(conv_id)
            _prev_sum = conversations.get_summary(conv_id)
            # Checkpoint resume: önceki tur araç limitinde yarım
            # kaldıysa "devam et" kaldığı yerden sürdürülsün.
            if not prep_note:
                prep_note = devam_note(
                    body.message,
                    (conversations.get(conv_id) or {}).get("messages"))
        elif not conv_id and not _isolated:
            history = _load_session_history()
        if _prev_sum:
            mem_ctx = (_prev_sum + "\n" + mem_ctx).strip()
        # Kademeli bağlam yönetimi: %80 → hafif özet, %95 → agresif rebuild
        ctx_limit = _eff_ctx_limit(active)
        probe = model_messages(body.message, history=history,
                               project_name=proj_name, memory_context=mem_ctx)
        usage = _est_tokens(probe) / max(ctx_limit, 1)
        if usage > 0.95:
            tier = "agresif"
            history, old_sum = _compress_history(history, keep_last=2,
                                                 summary_len=300)
        elif usage > 0.8:
            tier = "hafif"
            history, old_sum = _compress_history(history)
        else:
            tier, old_sum = "", ""
        if old_sum:
            mem_ctx = (mem_ctx + "\n" + old_sum).strip()
            if conv_id:
                conversations.set_summary(conv_id, old_sum)
            journal.append("system",
                           f"Bağlam sıkıştırma ({tier}): %{int(usage*100)} doluluk",
                           data={"conversation_id": body.conversation_id})
            if body.project_id:
                memory.remember(body.project_id, "summary",
                                f"Bağlam özeti ({tier}): {old_sum[:400]}",
                                source="auto-compress")

    # Vektör hafızası — kullanıcı mesajına anlamsal benzeyen anıları
    # bağlama ekle (recall'ın üstüne tamamlayıcı; hata sessizce geçer).
    _mem_used: list[dict] = []
    try:
        from marjio.core import vectormem as _vm  # noqa: PLC0415
        _vm.sync_memories_async(memory)  # arka plan — sohbeti bloklamaz
        _vm_hits = _vm.search(body.message, k=6,
                              project_id=body.project_id or None)
        if _vm_hits:
            _seen = {e.get("id") for e in memory.recall(
                body.project_id, limit=500)}
            # FAZ 2 — alaka filtresi vectormem.relevant_hits'te
            # (saf fonksiyon; semantic/hash eşik + dedup + varlık
            # örtüşmesi orada test edilir).
            _rel = _vm.relevant_hits(
                _vm_hits, body.message,
                exclude_refs={e.get("id") for e in memory.recall(
                    body.project_id, limit=500)})
            if _rel:
                _pnames: dict[str, str] = {}

                def _pname(pid: str) -> str:
                    if pid not in _pnames:
                        try:
                            _pnames[pid] = (workspaces.get(pid) or {}
                                            ).get("name") or pid[:8]
                        except Exception:  # noqa: BLE001
                            _pnames[pid] = pid[:8]
                    return _pnames[pid]

                _mem_used = [{"score": round(h.get("score", 0), 3),
                              "text": (h.get("text") or "")[:200]}
                             for h in _rel[:4]]
                _vctx = "\n".join(
                    f"- [hafıza {h['score']:.2f}] {h['text'][:200]}"
                    + (f" · {_pname(h['project_id'])}"
                       if h.get("project_id") else "")
                    for h in _rel[:4])
                mem_ctx = (mem_ctx + "\n" + _vctx).strip() \
                    if mem_ctx else _vctx
                # Çapraz proje öğrenme — aynı konu başka projede de
                # geçiyorsa modeli haberdar et ("X projesinde de..."
                # önerisinin hammaddesi).
                if body.project_id:
                    try:
                        _xhits = _vm.search(body.message, k=3,
                                            project_id=None)
                        _xother = [h for h in _xhits
                                   if h.get("project_id")
                                   and h["project_id"] != body.project_id
                                   and h.get("score", 0)
                                   > max(_vm.min_relevant_score()
                                         * 0.8, 0.25)][:2]
                        if _xother:
                            _xctx = ("Çapraz proje benzerliği — bu "
                                     "konu başka projelerde de geçiyor "
                                     "(istenirse belirt):\n" + "\n".join(
                                f"- [{_pname(h['project_id'])}] "
                                f"{h['text'][:160]}"
                                for h in _xother))
                            mem_ctx = (mem_ctx + "\n" + _xctx).strip() \
                                if mem_ctx else _xctx
                    except Exception:  # noqa: BLE001
                        pass
    except Exception:  # noqa: BLE001 — vektör katmanı opsiyonel
        pass

    # Kullanıcı profili — önceki sohbetlerden öğrenilen ilgi/tercih
    # özeti (ucuz, deterministik; model yüklemesi gerektirmez).
    try:
        from marjio.core import userprofile as _up  # noqa: PLC0415
        _upctx = _up.profile_context()
        if _upctx:
            mem_ctx = (mem_ctx + "\n" + _upctx).strip() \
                if mem_ctx else _upctx
        # Üslup İkizliği — cevap üslubunu kullanıcı tarzına hafifçe
        # uyarlar (yalnızca istatistiksel kanıt varsa).
        _style = _up.style_directive()
        if _style:
            mem_ctx = (mem_ctx + "\n" + _style).strip() \
                if mem_ctx else _style
    except Exception:  # noqa: BLE001
        pass

    # Karakter seviyesi — XP'den türeyen ton talimatı (seviye + form).
    try:
        from marjio.core import character as _ch  # noqa: PLC0415
        _cdir = _ch.directive()
        if _cdir:
            mem_ctx = (mem_ctx + "\n" + _cdir).strip() \
                if mem_ctx else _cdir
    except Exception:  # noqa: BLE001 — karakter katmanı opsiyonel
        pass

    collected_sources: list[dict] = []
    used_tools: list[str] = []
    # Turda yazılan/değiştirilen dosya yolları — worktree önerisi
    # gibi "bu tur ne kadar değişiklik yaptı" sinyalleri için.
    touched_files: set[str] = set()
    # Ajan araçlarının ürettiği artefaktlar (image_job, video_job,
    # audio) — dispatch yalnızca metin döndürdüğü için burada
    # toplanıp final yanıta eklenir; yoksa görsel sessizce kaybolur.
    agent_artifacts: list[dict] = []

    # Son gerçek dosya/araç işlemleri — modelin "neyi yaptım" sorularını
    # günlükten cevaplayabilmesi için (uydurma yerine gerçek kayıt).
    recent_actions = ""
    try:
        acts = [e for e in journal.tail(400)
                if e.get("kind") in ("file_change", "tool", "approval")
                and e.get("summary")]
        if acts:
            recent_actions = "\n".join(
                f"- {time.strftime('%d.%m %H:%M', time.localtime(e['ts']))} "
                f"{e['summary'][:110]}"
                for e in acts[-12:])
    except Exception:
        pass

    # Öğrenilen kullanıcı bilgileri/tercihleri sisteme enjekte edilir —
    # persona'da biriken 'user' kayıtları yanıt tarzını şekillendirir.
    try:
        prefs = [e for e in persona.entries("user", limit=40)
                 if e.get("kind") in ("tercih", "fact", "ad", "iş",
                                      "bilgi")]
        if prefs:
            lines = [f"- {e['text']}" for e in prefs[:12]]
            mem_ctx = (mem_ctx
                       + "\n\nKullanıcı hakkında bilinenler "
                         "(öğrenilmiş bilgiler — tercihler olarak "
                         "uygula, mutlak gerçek sayma):\n"
                       + "\n".join(lines)).strip()
    except Exception:
        pass

    # Çalışma zamanı bağlamı — model "kimsin / model kim / yeteneklerin"
    # sorularını gerçek durumla cevaplayabilsin (uydurma yok).
    rt_lines = [
        f"- Tarih/saat: {time.strftime('%d.%m.%Y %H:%M')}",
        f"- Yetki modu: {engine.mode.value}",
        "- Arayüz: Marjio web arayüzü (pywebview masaüstü "
        "penceresi veya tarayıcı, /m mobil PWA).",
        "- Yeteneklerin: dosya okuma/yazma/düzenleme, klasör "
        "oluşturma/silme (onaylı), komut çalıştırma, web arama + "
        "sayfa okuma, git (salt-okunur), python_exec, çoklu dosya "
        "düzenleme, içerik arama, apply_patch, zamanlanmış "
        "hatırlatma/otomasyon (onaylı), video üretimi, görsel analizi.",
        "- Zamansal sorular ('dün ne yaptın') sistemce journal'dan "
        "cevaplanır; '/ozet', '/rapor', '/hatirlat', '/derin', "
        "'/modeller' komutları mevcut.",
    ]
    # Ruh modu — kişilik/mizah seviyesi (Ayarlar > chat > personality
    # veya `/ruh <mod>` komutuyla değişir)
    _RUH = {
        "kuru": ("RUH MODU: kuru — ince, hafif espiriler serbest; "
                 "çoğu zaman ciddi ama bazen iğneleyici espri yaparsın. "
                 "Abartılı emoji kullanma."),
        "normal": ("RUH MODU: normal — samimi ve dengeli; gerektiğinde "
                   "hafif espri, genelde net ve sade."),
        "espri": ("RUH MODU: espri — enerjik ve esprili; espri, "
                  "benzetme ve emoji serbest, işi asla savsaklamadan."),
        "resmi": ("RUH MODU: resmi — mesafeli, profesyonel, kuru "
                  "mizah bile seyrek."),
        "ruh": ("RUH MODU: ruh — tam kişilik: karizmatik, bazen "
                "felsefi iğnelemeler, kuru mizah ustası; uzun görevlerde "
                "bile kişiliğinden taviz vermez ama asla kabalaşmaz."),
    }
    try:
        pers = settings.get("chat", "personality", "kuru")
    except Exception:
        pers = "kuru"
    rt_lines.append(_RUH.get(pers, _RUH["kuru"]))
    # Q5 — kullanıcının karakter tonu tercihleri (persona grubu)
    try:
        _tone = [f"{k}={settings.get('persona', k, '')}"
                 for k in ("hitap", "emoji", "uzunluk", "ses_tonu")]
        if any("=" in t and not t.endswith("=") for t in _tone):
            rt_lines.append(
                "KARAKTER TONU (Q5): " + ", ".join(_tone) +
                " — kullanıcının hitap/emoji/uzunluk/ton tercihine uy.")
    except Exception:
        pass
    # Sesli asistan tonu — tts_persona/tts_style ayarları metin
    # tarzına da yansır (TTS aynı metni okur; ton uyumu için).
    try:
        _tp = settings.get("media", "tts_persona", "")
        _ts = settings.get("media", "tts_style", "")
        if _tp or _ts:
            rt_lines.append(
                "- Sesli asistan tonu (yanıtların karakteri/üslubu "
                "bunu yansıtmalı): persona=" + (_tp or "-")
                + (", stil=" + _ts if _ts else ""))
    except Exception:
        pass
    # Kullanıcının özel komut araçları — modelin çağırabilmesi için
    # ad + açıklama listele (custom:<ad>, args=argüman).
    try:
        cts = [t for t in customtools.list_tools()
               if t.get("enabled", True)]
        if cts:
            items = "; ".join(
                f"{t['name']}" + (f" ({t['description'][:60]})"
                                 if t.get("description") else "")
                for t in cts[:12])
            rt_lines.append("Özel komut araçların — "
                            "{\"tool\":\"custom:<ad>\",\"args\":\"<arg>\"} "
                            "biçiminde çağır:\n" + items)
    except Exception:
        pass
    if active is not None:
        rt_lines.insert(0, f"- Aktif model: {active.name} "
                           f"(backend: {active.backend}, "
                           f"profil: {active.profile})")
        rt_lines.append("- Sen bu model üzerinde çalışan Marjio "
                        "asistanısın; 'model kim' sorusuna yukarıdaki "
                        "model adını söyle.")
    else:
        rt_lines.append("- Aktif model yok — sohbet için model "
                        "seçilmeli.")
    # Donanım gerçekleri — "sistem/bilgisayar özellikleri" sorularında
    # modelin uydurma yapmasını engeller (i7/RTX4090 vakası, 2.3.5).
    # Rapor 10 dk önbellekli; ~40 token ekler.
    try:
        _hw = HardwareProbe.report()
        _gpu = _hw.get("gpu") or {}
        _gpu_txt = (_gpu.get("name") or "yok")
        if _gpu.get("vram_gb"):
            _gpu_txt += f" ({_gpu['vram_gb']} GB VRAM)"
        rt_lines.append(
            "- Donanım (doğrulanmış, uydurma YAPMA): "
            f"CPU {_hw.get('cpu') or '?'}, "
            f"RAM {_hw.get('ram_gb') or '?'} GB, GPU {_gpu_txt}, "
            f"OS {_hw.get('os') or '?'}. Donanımla ilgili sorularda "
            "SADECE bunları söyle; emin değilsen run_command ile "
            "sorgula.")
    except Exception:
        pass
    # Proaktif bağlam: model günün programını/onayları/yarım görevleri
    # her turda bilir — "toplantım var mı?" gibi soruları uydurmadan
    # cevaplar. Hava 30 dk önbellekli; toplam ~400 karakterle sınırlı.
    try:
        _pro = _proactive_context()
        if _pro:
            rt_lines.append("- Güncel durum (canlı):\n  "
                            + "\n  ".join(_pro)[:400])
    except Exception:
        pass
    # Prosedürel bellek — benzer başarılı iş varsa model "geçen sefer"
    # diye değinebilir; gerçek zamanlı talimat değil, hafıza notu.
    # Hit ayrıca resp meta'sına taşınır → UI "tekrar uygula" çipi.
    _proc_hit = None
    try:
        _phit = procedures.recall(body.message,
                                  getattr(body, "project_id", None))
        if _phit:
            _proc_hit = _phit["procedure"]
            rt_lines.append("- " + procedures.note_for(_phit))
    except Exception:
        pass
    # Niyet grafı — mesajla ilişkili kayıtlı varlıkların kenarları
    try:
        _gnote = intent_graph.context_note(
            body.message, getattr(body, "project_id", None))
        if _gnote:
            rt_lines.append("- " + _gnote)
    except Exception:
        pass
    # Karşı-öngörü — mesajdaki dosya yolları risk taşıyorsa model
    # kullanıcıyı doğal dille uyarır (yanlış proje / sistem dizini)
    try:
        _rnote = counterpredict.risk_note(
            body.message, getattr(body, "project_id", None))
        if _rnote:
            rt_lines.append("- " + _rnote)
    except Exception:
        pass
    # Meta-öğrenme — son ajan turlarında sık hata veren araçlar
    # (5 dk önbellekli; model hatalı aracı tekrar denemesin diye)
    try:
        _thnote = _tool_health_note()
        if _thnote:
            rt_lines.append("- " + _thnote)
    except Exception:
        pass
    # PLAN-3.0 Faz 2.3 — son otomatik test koşusu sonucu (30 dk taze)
    try:
        _tnote = testwatch.context_note(proj_root)
        if _tnote:
            rt_lines.append("- " + _tnote)
    except Exception:
        pass
    # Bağlı hesaplar — OAuth ile açılan servisler modelin "hesabım
    # bağlı" demesini ve ilgili aracı kullanmasını sağlar.
    try:
        from marjio.core import connections as _conns, gmail as _gm
        _conn_lines = []
        try:
            _g = _conns.ConnectionStore().get("google")
            if isinstance(_g, dict) and _g.get("account_id"):
                _who = _g.get("display_name") or _g.get("email") or ""
                _conn_lines.append(
                    "- Google hesabı BAĞLI"
                    + (f" ({_who})" if _who else "")
                    + " → gmail aracı kullanılabilir "
                      "(list/search/read/send)")
        except Exception:
            pass
        if _gm.is_connected():
            pass  # google zaten yukarıda listelendi
        else:
            _conn_lines.append(
                "- Google hesabı bağlı DEĞİL — mail isteğinde "
                  "gmail aracını çağırma, kullanıcıyı Ayarlar → "
                  "Hesap Bağla'ya yönlendir")
        if _conn_lines:
            rt_lines.append("BAĞLI HESAPLAR:\n" + "\n".join(_conn_lines))
    except Exception:
        pass
    # FAZ 3 — yetenek-keşif: eylem isteğinde araç envanteriyle
    # mesajı eşleştir; güçlü aday varsa "yapamıyorum" demeden önce
    # modelin envanteri kontrol etmesini sağla. Dedektör kapısı:
    # yalnız eylem istekleri (soru/sohbet/yazı metni muaf).
    # _cap_suggest: tur sonunda isabet ölçümü için döndürülür.
    _cap_suggest: list[dict] = []
    try:
        from marjio.core import capabilitymatch as _cm  # noqa: PLC0415
        from marjio.core import stall_detect as _sd  # noqa: PLC0415
        from marjio.core.orc_agent import (  # noqa: PLC0415
            _is_action_request as _act_req)
        # Önce ucuz eşleşme; aday çıkarsa eylem kapısını kontrol et —
        # soru/sohbet turlarında embed çağrısı boşa gitmesin.
        _extra_tools = []
        try:
            _extra_tools = [
                {"name": t.get("name"),
                 "description": t.get("description") or ""}
                for t in customtools.list_tools()
                if t.get("enabled", True)]
        except Exception:  # noqa: BLE001
            pass
        # MCP araçları da aday envanterine girer — all_tools()
        # describe_for_prompt'taki çağrıyla aynı 300sn önbelleği
        # paylaşır, ek maliyet yok denecek kadar az.
        try:
            _extra_tools += [
                {"name": f"mcp:{t.get('server')}:{t.get('name')}",
                 "description": (t.get("description") or "")
                 .split("\n")[0]}
                for t in _mcp.all_tools()]
        except Exception:  # noqa: BLE001
            pass
        _sug = _cm.suggest(body.message, extra_tools=_extra_tools,
                           limit=3)
        if (_sug and (_act_req(body.message)
                      or _sd.is_action_request(body.message))):
            # Güçlü tek aday veya belirgin fark — belirsiz beraberlikte
            # sustur ("proje analiz et" → project_status yanlış adayı)
            if _sug and (_sug[0]["score"] >= 4.0
                         or (len(_sug) == 1
                             or _sug[0]["score"] - _sug[1]["score"]
                             >= 1.0)):
                _sl = "; ".join(
                    f"{s['name']} — {s['hint'][:80]}"
                    for s in _sug)
                rt_lines.append(
                    "ARAÇ ADAYI (istekle en alakalı yetenek — "
                    "uygunsa kullan; 'yapamıyorum' demeden önce "
                    "bunu değerlendir): " + _sl)
                _cap_suggest = _sug
    except Exception:  # noqa: BLE001 — öneri katmanı opsiyonel
        pass
    runtime_ctx = "\n".join(rt_lines)

    try:
        mcp_tools_txt = _mcp.describe_for_prompt(
            query=body.message)
    except Exception:
        mcp_tools_txt = ""
    # Faz 20 — SKILL.md paketleri: eşleşen beceri talimatları
    # extra_system'e eklenir (pasif bilgi; araçlar yine politika kapılı).
    # v2.4.0 Faz 3b: proje stack'i (dosya uzantıları → domain) ikinci
    # sinyal olarak skora girer; seçilen paketler journal'a yazılır
    # (3c telemetri — hangi pack'in ne zaman girdiği ölçülür).
    try:
        _stk_domains = skillpacks.detect_stack_domains(proj_root) \
            if proj_root else set()
        _sel_packs: list = []
        _skill_txt = skillpacks.instructions_for_task(
            body.message, domains=_stk_domains, sel_out=_sel_packs)
        # Proje-bazlı pack'ler (.marjio/packs/) — her zaman aktif
        _pp = skillpacks.project_pack_blocks(proj_root) \
            if proj_root else ""
        if _pp:
            _skill_txt = (_pp + "\n\n" + _skill_txt) if _skill_txt \
                else _pp
            _sel_packs.append("proje-pack")
        if _sel_packs:
            journal.append("system",
                           "Skillpack enjekte: "
                           + ", ".join(dict.fromkeys(_sel_packs))
                           + (f" [stack: {','.join(sorted(_stk_domains))}]"
                              if _stk_domains else ""))
    except Exception:
        _skill_txt = ""
    _extra = "\n\n".join(x for x in (mcp_tools_txt, _skill_txt) if x)
    # Derin analiz modu — yalnız sohbet/analiz sorularında; eylem
    # isteklerinde araç akışını bozmasın. Native think flag'i ayrıca
    # _llm_call tarafında modele göre eklenir.
    try:
        if settings.get("chat", "deep_analysis", False):
            from marjio.core import stall_detect as _sd2  # noqa
            from marjio.core import thinking as _th2  # noqa
            from marjio.core.orc_agent import (  # noqa: PLC0415
                _is_action_request as _ar2)
            if not (_ar2(body.message)
                    or _sd2.is_action_request(body.message)):
                _extra = ((_extra + "\n\n") if _extra else "") \
                    + _th2.DEEP_ANALYSIS_NOTE
    except Exception:  # noqa: BLE001
        pass
    # Güncel sohbet özeti — history penceresi (son ~10 mesaj) ve
    # compaction eski turları düşürünce model komutları/eylemleri
    # unutuyordu. Rolling digest ham mesajlardan her tur yeniden
    # üretilir; compaction'dan bağımsız çalışır.
    try:
        if conv_id:
            from marjio.core import convrecall as _cr  # noqa: PLC0415
            _rd = _cr.rolling_digest(
                (conversations.get(conv_id) or {}).get("messages"))
            if _rd:
                mem_ctx = (mem_ctx + "\n\nBU SOHBETİN GÜNCEL ÖZETİ "
                           "— BAĞLAYICIDIR: ilk komutların, kalıcı "
                           "talimatların ve son turların burada; "
                           "bunlara aykırı davranma:\n" + _rd).strip()
    except Exception:  # noqa: BLE001
        pass
    # Görüntülenen eser (canvas) bağlamı — kullanıcı Eserler panelinde
    # açık eser varken 'seçili canvas', 'şu anki sayfa', 'bunu
    # projeye taşı' gibi göndermeler yapabilir; model eserin ne
    # olduğunu ve içeriğinin başını görmeli.
    try:
        _aid = getattr(body, "artifact_id", None) or ""
        if _aid:
            from marjio.core import artifacts as _arts  # noqa: PLC0415
            _a = _arts.get(_aid)
            if _a:
                _prev = str(_a.get("content") or "")[:400]
                mem_ctx = (mem_ctx + "\n\n[Arayüz bağlamı — kullanıcı "
                           f"yakın zamanda '{_a.get('title')}' "
                           f"eserini görüntüledi ({_a.get('kind')}, "
                           f"v{_a.get('current')}, "
                           f"{len(str(_a.get('content') or ''))} kr). "
                           "'seçili/eser/canvas/şu anki/bunu' "
                           "göndermeleri buna işaret eder. Tam "
                           "içerik gerekiyorsa artifacts.get(" +
                           _aid + ") veya dosya yolu kullan."
                           + ("\nİçerik başı:\n" + _prev if _prev
                              else "")).strip()
    except Exception:  # noqa: BLE001
        pass
    messages = model_messages(body.message, history=history,
                              project_name=proj_name,
                              project_root=proj_root,
                              memory_context=mem_ctx,
                              recent_actions=recent_actions,
                              runtime_context=runtime_ctx,
                              extra_system=_extra or None)
    if prep_note:
        messages.append({"role": "user", "content": prep_note})

    return {"messages": messages, "proj_root": proj_root,
            "_mem_used": _mem_used,
            "_cap_suggest": _cap_suggest,
            "collected_sources": collected_sources,
            "used_tools": used_tools,
            "touched_files": touched_files,
            "agent_artifacts": agent_artifacts,
            "procedure": (_proc_hit and {
                "id": _proc_hit.get("id"),
                "title": _proc_hit.get("title"),
                "uses": _proc_hit.get("uses"),
                "sample": str(_proc_hit.get("message_sample")
                              or "")[:300]})}
