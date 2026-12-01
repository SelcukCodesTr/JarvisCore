"""_chat_impl kapanış bölümü — ikinci göz, doğrulama, meta/trace.

Faz C6: _impl.py'den ayrıldı. finish_turn() turun son ~300 satırlık
bölümünü tek fonksiyonda toplar: review_pass + otomatik sağlık
incelemesi, think/unparsed temizliği, iddia+kaynak doğrulaması,
öğrenme sinyalleri (persona/skill/intent-önerisi/isim), checkpoint,
rapor/zaman çizelgesi, sağlık skoru, karakter XP ve trace sözlüğü.

Dönen dict _chat_impl'in final return literal'ini besler; reply
değişiklikleri (ikinci göz, doğrulama notları, uicard) burada yapılır.

App store'larına erişim ImplObjectProxy ile çağrı anında çözülür —
test monkeypatch'leri (`_impl.*` / `srv.*`) görünür kalır.
"""
from __future__ import annotations

import re
import time
from typing import Any

from marjio.server._app_proxy import (
    ImplObjectProxy as _ImplObjectProxy,
    ImplPendingToolsProxy as _ImplPendingToolsProxy,
)

for _n in ('_activity', '_activity_done', '_eff_ctx_limit',
           '_est_tokens', '_resolve_conv_id', 'conversations',
           'engine', 'errordetect', 'journal', 'persona',
           'settings', 'testwatch', 'verify_claims'):
    globals()[_n] = _ImplObjectProxy(_n)
_pending_tools = _ImplPendingToolsProxy()

# İkinci göz çıktısında meta-eleştiri kalıpları — model 'OK' yerine
# cevabın eleştirisini/incelemesini yazarsa reply'i ezmemeli.
_REVIEW_META_RE = re.compile(
    r"(?im)^[ \t#>*_\-]*"
    r"(?:eleştiri|eleştirel|sorunlar?|kritik|değerlendirme|"
    r"düzeltilmiş\s+(?:h[âa]l[ıi]?|cevap|yan[ıi]t|versiyon)|"
    r"critique|issues?|problems?|review)\s*[:：]")


def finish_turn(*, body, active, messages, reply, used, review_call,
                agent, vision_note, llm_meta, research_mode,
                collected_sources, used_tools, proj_root, intent,
                req_mode, t0, ar_finish, mem_used) -> dict[str, Any]:
    """Tur kapanışını yürütür; _chat_impl'in ihtiyaç duyduğu çıktıları
    dict olarak döndürür (reply dahil — mutasyonlar burada yapılır)."""
    agent = agent or {}

    # İkinci göz (review_pass): model yanıtını bir kez eleştirip
    # gerekirse düzeltilmiş halini üretir — swarm-lite, aynı model.
    # PLAN-3.0 Faz 2.2: ayar kapalıyken bile sağlık sinyalleri
    # kötüyse (parse hatası / çoğu araç çıktısı hata / boş yanıt)
    # otomatik bir inceleme turu çalışır — tek seferlik.
    _auto_review = False
    try:
        _ag_r = agent
        _bo, _to = errordetect._tool_error_rate(
            _ag_r.get("tool_outputs"))
        _auto_review = bool(
            _ag_r.get("unparsed_tool_blocks")
            or (_to >= 2 and _bo / _to >= 0.5)
            or not str(reply or "").strip())
    except Exception:
        _auto_review = False
    try:
        if (review_call is not None
                and (settings.get("chat", "review_pass", False)
                     or _auto_review)
                and not str(reply).startswith(
                    ("Model hatası", "Model yüklenemedi"))
                and len(str(reply).strip()) > 3):
            _activity("llm", "İkinci göz turu")
            try:
                rev_msgs = messages + [
                    {"role": "assistant", "content": reply},
                    {"role": "user", "content":
                     "Yukarıdaki yanıtı denetle. Çıktın kullanıcıya "
                     "gidecek SON metin olacak — hata, eksik veya "
                     "belirsizlik varsa YALNIZCA düzeltilmiş son metni "
                     "ver; 'Eleştiri', 'Sorunlar', 'Düzeltilmiş hali:' "
                     "gibi başlık, liste veya meta-açıklama YAZMA. "
                     "Sorun yoksa yalnızca 'OK' yaz."}]
                rev = str(review_call(rev_msgs)).strip()
            finally:
                _activity_done("llm")
            # Meta-eleştiri koruması: model 'OK' yerine cevabın
            # ELEŞTİRİSİNİ yazarsa (saha: 'Eleştiri: Yanıt eksik...',
            # 'Sorunlar: 1-2-3', 'Düzeltilmiş hâl:') bu metin cevabın
            # yerine geçmemeli — orijinal reply korunur.
            if rev and not rev.upper().startswith("OK"):
                if _REVIEW_META_RE.search(rev):
                    journal.append(
                        "system",
                        "İkinci göz meta-çıktı üretti — reddedildi, "
                        "orijinal yanıt korundu",
                        data={"snippet": rev[:200]})
                else:
                    reply = rev
                    journal.append("system",
                                   "İkinci göz turu yanıtı düzeltti"
                                   + (" (otomatik — sağlık sinyali)"
                                      if _auto_review
                                      and not settings.get(
                                          "chat", "review_pass", False)
                                      else ""))
    except Exception:
        pass

    if vision_note:
        reply = vision_note + reply

    # Düşünme metni: reasoning_content veya <think> blokları
    thinking = llm_meta.get("reasoning", "")
    think_m = re.search(r"<think>(.*?)</think>", reply, re.DOTALL)
    if think_m:
        thinking = thinking or think_m.group(1).strip()
        reply = re.sub(r"<think>.*?</think>", "", reply,
                       flags=re.DOTALL).strip()

    # Parse edilemeyen tool bloğu: ham blok gizlenir (R2), ancak sayı
    # cevap meta'sına taşınır ve UI'da zarif bir uyarı rozetine dönüşür.
    # İlk karşılaşmada bir kezlik format ipucu eklenir (FIX-2.0.2).
    _unp_n = 0
    _unp_hint = False
    try:
        _unp = agent.get("unparsed_tool")
        _unp_n = int(agent.get("unparsed_tool_blocks") or 0)
        if _unp_n:
            journal.append("system", "Parse edilemeyen tool bloğu",
                           data={"snippet": _unp, "blocks": _unp_n})
            _msgs = (conversations.get(_resolve_conv_id(body)) or {}).get(
                "messages") or []
            _unp_hint = not any(
                (m.get("meta") or {}).get("unparsed_tool_blocks")
                for m in _msgs if isinstance(m, dict))
            if _unp_hint:
                reply += ("\n\n_ℹ İpucu: araç çağrılarını "
                          "```tool\n{...}\n``` biçiminde ver; tanınmayan "
                          "bloklar güvenle atlanır._")
    except Exception:
        _unp_hint = False

    # İddia doğrulama (Faz 16): yanıtın işlem iddialarını bu turda
    # gerçekten çalışan araçlarla çapraz kontrol et; şüphede şeffaf
    # uyarı notu düş ve journal'a kaydet.
    _vwarns: list = []
    try:
        _vtools = agent.get("tools") or used_tools
        _vouts = agent.get("tool_outputs")
        # Bu turda araç yoksa iddia, bir önceki turun değiştirici
        # araç çalışmasına atıf yapıyor olabilir — yanlış pozitif
        # uyarıyı bastırmak için önceki assistant metasına bak.
        try:
            from marjio.core import orc_claims as _oc  # noqa: PLC0415
            _cm = (conversations.get(_resolve_conv_id(body)) or {}) \
                .get("messages") or []
            _last_a = next((m for m in reversed(_cm)
                            if m.get("role") == "assistant"), {})
            _prev_tools = ((_last_a.get("meta") or {}).get("tools")) \
                or []
            _recent_effect = _oc._effected(
                [str(t).lower() for t in _prev_tools])
        except Exception:  # noqa: BLE001
            _recent_effect = False
        _vwarns = verify_claims(reply, _vtools, base_dir=proj_root,
                                tool_outputs=_vouts,
                                pending_tools=list(_pending_tools),
                                recent_effect=_recent_effect,
                                user_message=body.message)
        if _vwarns:
            reply += ("\n\n_⚠ Doğrulama notu: " + "; ".join(_vwarns)
                      + " — bu iddialar araç kaydıyla desteklenmiyor._")
            journal.append("verify", "İddia doğrulama uyarısı",
                           data={"warnings": _vwarns,
                                 "tools": _vtools[:10]})
    except Exception:
        pass

    # Kaynak atfı denetimi (A2): araştırma modunda web aracı kaynak
    # topladıysa yanıt en az bir kaynağa atıf yapmalı — 'kaynak', URL
    # ya da kaynak domain'i geçmeli; yoksa şeffaf not düşülür.
    try:
        if research_mode and collected_sources:
            low_r = reply.lower()
            cited = ("kaynak" in low_r or "source" in low_r
                     or "http" in low_r or any(
                         (s.get("url") or "").split("/")[2]
                         .replace("www.", "") in low_r
                         for s in collected_sources[:8] if s.get("url")))
            if not cited:
                reply += ("\n\n_⚠ Doğrulama notu: araçlar kaynak topladı "
                          "ancak yanıt kaynak göstermedi — bulgular "
                          "doğrulanmadan kullanılamaz._")
                journal.append("verify", "Kaynak atfı eksik",
                               data={"sources": len(collected_sources)})
    except Exception:
        pass

    journal.append("chat", body.message[:200],
                   data={"project_id": body.project_id, "reply_len": len(reply),
                         "backend": used})
    # Kalıcılık endpoint sarmalayıcılarında yapılır (_persist_chat) —
    # deterministik erken dönüşler de aynı şekilde arşive düşsün.
    # Öğrenme: bu turdan persona'ya kaydet (deterministik, model çağrısız)
    try:
        persona.learn_from_exchange(
            body.message, reply, collected_sources, used_tools,
            project_id=body.project_id)
        from marjio.core import skills as _skills
        new_skill = _skills.observe(body.message, used_tools)
        if new_skill:
            journal.append(
                "system",
                f"Skill adayı: {new_skill['id']} ({len(new_skill['tools'])} araç, "
                f"{new_skill['hits']} tekrar)",
                data={"skill_id": new_skill["id"]})
    except Exception:
        pass

    # P7 — tekrarlanan niyet izleme + proaktif öneri (onay anında kayıt
    # /api/intent-suggestions/confirm ucunda yapılır).
    try:
        import json as _json
        from urllib.parse import quote as _quote
        from marjio.core.intentsuggest import (
            normalize as _norm_intent, store as _intent_store)
        _irec = _intent_store.observe(body.message)
        if _irec and _intent_store.should_suggest(body.message):
            _itxt = _intent_store.suggest(body.message)
            if _itxt:
                # S13 — P7 önerisi düz metin değil, kabul/red/geri al
                # düğmeli kart (backend endpoint'leri zaten var).
                _ikey = _norm_intent(body.message) or ""
                _actions = [
                    {"label": "✅ Kabul et",
                     "api": "/api/intent-suggestions/confirm",
                     "method": "POST",
                     "body": {"intent": _ikey, "text": "evet"}},
                    {"label": "❌ Reddet (30 gün)",
                     "api": "/api/intent-suggestions/confirm",
                     "method": "POST",
                     "body": {"intent": _ikey, "text": "hayır"}},
                    {"label": "↩ Geri al",
                     "api": "/api/intent-suggestions/" + _quote(_ikey, safe=""),
                     "method": "DELETE"},
                ]
                # Tekrarlanan istek zamansal ifade taşıyorsa rutin
                # alternatifi de sunulur ("her sabah haberleri oku"
                # → komut değil, günlük ajan görevi).
                try:
                    _lowm = _norm_intent(body.message) or ""
                    if re.search(r"her\s+(gun|sabah|aksam|pazartesi|"
                                 r"sali|carsamba|persembe|cuma|"
                                 r"cumartesi|pazar)|sabahleyin|"
                                 r"aksamleyin|gunluk|haftalik|"
                                 r"hergun|her hafta", _lowm):
                        _tm = re.search(r"(\d{1,2})[:.](\d{2})",
                                        body.message or "")
                        _rtime = (f"{int(_tm.group(1)):02d}:"
                                  f"{_tm.group(2)}"
                                  if _tm and int(_tm.group(1)) <= 23
                                  and int(_tm.group(2)) <= 59
                                  else "09:00")
                        _actions.append({
                            "label": f"🔁 Rutin yap ({_rtime})",
                            "api": "/api/routines",
                            "method": "POST",
                            "body": {"name": _itxt[:80],
                                     "prompt": _itxt[:200],
                                     "type": "daily",
                                     "time": _rtime}})
                except Exception:  # noqa: BLE001
                    pass
                _icard = {
                    "title": "💡 Tekrarlanan istek — komut önerisi",
                    "rows": [{"k": "Öneri", "v": _itxt}],
                    "actions": _actions,
                }
                reply += ("\n\n```uicard\n" +
                          _json.dumps(_icard, ensure_ascii=False) + "\n```")
    except Exception:
        pass
    # P2 — ilk öğrenilen adda görünür onay sorusu
    try:
        _name_m = re.search(
            r"(?:benim adım|adım|ben\s+)\s+([A-ZÇĞİÖŞÜ][a-zçğıöşü]{1,20})\b",
            body.message or "")
        if _name_m and not (re.search(r"doğru mu|değil mi", reply or "", re.I)):
            reply += (f"\n\n😊 Adını **{_name_m.group(1)}** olarak kaydettim, "
                      "doğru mu?")
    except Exception:
        pass

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    # Gerçek usage (son model çağrısının prompt_tokens'ı) varsa tahmin
    # yerine o kullanılır — ctx göstergesi artık ölçüm bazlı.
    ctx_used = int((agent or {}).get("ctx_peak") or 0) \
        or _est_tokens(messages)
    ctx_limit = _eff_ctx_limit(active)
    eff_mode = req_mode.value if req_mode else engine.mode.value
    # Checkpoint: ajan araç turu limitine çarptıysa/erken kapandıysa
    # görevi işaretle — "devam et" ile resume edilir.
    _ckpt = bool(agent
                 and (agent.get("limit_reached")
                      or agent.get("final") is False))
    # Tur-sonu meta'sı çalışma kaydına yazılır — resume_note
    # 'Open risks' satırını buradan üretir (jüri 'eksik' dediyse
    # devam eden model bunu görür).
    _dod_meta = {k: v for k, v in (agent.get("dod") or {}).items()
                 if v not in (False, None, 0, "")}
    _meta_extra = {k: agent[k] for k in ("ctx_peak", "microcompact")
                   if agent.get(k)}
    ar_finish(meta={"dod": _dod_meta, "checkpoint": _ckpt,
                    **_meta_extra})
    # Faz 0 — run otopsisi: biten turun deterministik ard-noblemesi.
    # Bulgu varsa journal'a düşer (sonraki testlerde kanıt kaynağı);
    # temiz run'da sessiz kalır. Gerçek attribution LLM'e bırakılmaz —
    # tüm sinyaller trajektoriden çıkar (AgentErrorTaxonomy).
    try:
        from marjio.core import runautopsy as _ra  # noqa: PLC0415
        _aut = _ra.analyze_agent(agent)
        if _aut.get("tags"):
            journal.append(
                "system", "Run otopsisi",
                data={"tags": _aut["tags"], "verdict": _aut["verdict"],
                      "features": _aut.get("features"),
                      "detail": _aut.get("detail")})
    except Exception:  # noqa: BLE001
        pass
    # O1/O2 — gerçek araç adımları (süre + çıktı), ajan kaydından gelir.
    _durations = agent.get("tool_durations") or []
    _steps = [{"label": str(o.get("tool") or "araç"),
               "tool": str(o.get("tool") or ""),
               "status": "done",
               "duration_ms": int(_durations[i]) if i < len(_durations) else 0,
               "detail": str(o.get("text") or "")[:300]}
              for i, o in enumerate(agent.get("tool_outputs") or [])
              if isinstance(o, dict)]
    _timeline = {"steps": _steps,
                 "elapsed_ms": sum(s["duration_ms"] for s in _steps)}
    _tools = agent.get("tools") or None
    _report = None
    if _steps or collected_sources:
        try:
            from marjio.core.runreport import build_result_report
            _report = build_result_report(
                _steps, {"sources": len(collected_sources),
                         "tools": len(_steps)})
        except Exception:
            _report = {"files": 0, "tests": 0,
                       "warnings": 0, "sources": len(collected_sources),
                       "tools": len(_steps), "changed_files": [],
                       "text": f"✅ {len(_steps)} adım · "
                               f"{len(collected_sources)} kaynak",
                       "undo_available": False}
    # PLAN-3.0 Faz 2.3 — kod düzenleme araçları çalıştıysa ve proje
    # kökünde test altyapısı varsa arka planda pytest koşusu atılır;
    # sonuç data/last_tests.json'a yazılır ve sonraki turun
    # runtime_ctx'ine "son test" notu olarak girer (bloklamaz).
    try:
        if proj_root and set(_tools or []) & {
                "write_file", "edit_file", "multi_edit",
                "apply_patch"}:
            testwatch.maybe_schedule(proj_root,
                                     project_id=body.project_id)
    except Exception:
        pass
    _health = errordetect.health_score(
        reply=reply, tools=_tools,
        tool_outputs=agent.get("tool_outputs"),
        unparsed_tool_blocks=_unp_n,
        verify_warnings=_vwarns,
        model_retries=int(agent.get("retries") or 0),
        overflow_retry=bool(agent.get("context_overflow")))
    # Karakter XP — turun sağlık/araç sinyalinden deterministik ödül.
    # Seviye atlanırsa journal'a düşer; reply'e eklenmez (stream
    # güvenliği), meta üzerinden UI'ya taşınır.
    _char_leveled = None
    _char_level = None
    try:
        from marjio.core import character as _ch  # noqa: PLC0415
        _cw = _ch.turn(_health.get("level") or "ok",
                       tools_used=bool(_tools))
        _char_leveled = _cw.get("leveled")
        _char_level = _cw.get("level")
        if _char_leveled:
            journal.append("system",
                           f"Karakter seviyesi atlandı: {_char_leveled}",
                           data={"xp": _cw.get("xp"),
                                 "domain": "profil"})
    except Exception:  # noqa: BLE001 — karakter katmanı opsiyonel
        pass
    # PLAN-3.0 Faz 4.1 — tur karar izi: rota/niyet/bağlam/araçlar/sağlık
    # konuşma meta'sına yazılır; `/neden` ve UI detay kutusu buradan okur.
    _trace = {
        "route": ("kural" if intent else
                  ("ajan" if _tools else "model")),
        "intent": (intent or {}).get("tool"),
        "backend": used,
        "model": active.name if active else None,
        "mode": eff_mode,
        "ctx_used": ctx_used, "ctx_limit": ctx_limit,
        "memories": len(mem_used or []),
        "sources": len(collected_sources or []),
        "tools": list(_tools or []),
        "steps": len(_steps or []),
        "unparsed_tool_blocks": _unp_n or 0,
        "health_level": _health.get("level"),
        "health_score": _health.get("score"),
    }
    return {"reply": reply, "thinking": thinking[:4000] if thinking else "",
            "unparsed_tool_blocks": _unp_n,
            "unparsed_tool_hint": _unp_hint,
            "health": _health, "trace": _trace,
            "char_level": _char_level, "char_leveled": _char_leveled,
            "elapsed_ms": elapsed_ms,
            "ctx_used": ctx_used, "ctx_limit": ctx_limit,
            "eff_mode": eff_mode,
            "steps": _steps, "timeline": _timeline, "report": _report,
            "tools": _tools, "agent": agent,
            "checkpoint": _ckpt}
