"""Sohbet motoru + ekip/swarm endpoint'leri.

C1: artık app.py global namespace'ine `exec` edilmez; gerçek bir modüldür.
App'e ait durumlar `_srv` üzerinden tembel (late-binding) okunur; böylece
`monkeypatch.setattr(app, ...)` çağrıları görünür kalır.
"""
from __future__ import annotations

import ast
import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from marjio.core import subagents, testwatch
from marjio.core.hardware_probe import HardwareProbe
from ._impl_backends import run_backends as _run_backends
from ._impl_ctx import build_context as _build_ctx
from ._impl_finish import finish_turn as _finish_turn
from ._impl_guards import run_guards as _run_guards
from marjio.server import app as _srv

router = APIRouter()

# app.py bu modülü import etmeden önce tüm bu isimleri tanımlar.
for _n in ('Action', 'ActionType', 'ChatIn', 'MAX_TOOL_ROUNDS', 'ToolCallIn', '_PENDING_LOCK', '_TOOL_MAP', '_active_model', '_activity', '_activity_done', '_approve_pending', '_brief_reply', '_checkpoint_reply', '_clipboard', '_create_project', '_extract_video_frames', '_get_active_id', '_gpu_busy_reply', '_list_models_reply', '_load_args', '_load_session_history', '_mcp', '_mode_enum', '_model_fit_warning', '_model_status_reply', '_ollama_model_name', '_pending_save', '_pending_tools', '_proactive_context', '_reject_pending', '_report_reply', '_research_query', '_weekly_report', '_stt_lang', '_switch_model', '_temporal_recall', '_tools_mod', '_tts_voice', '_video_intent_path', '_vision_args', '_watchfolders', 'agentruns', 'app', 'compress_agent_messages', 'conversations', 'counterpredict', 'customtools', 'devam_note', 'engine', 'errordetect', 'intent_graph', 'journal', 'llm', 'media', 'memory', 'model_messages', 'models', 'norm_special', 'normalize_path', 'ollama', 'persona', 'planner', 'procedures', 'reminders', 'rule_intent', 'run_agent', 'settings', 'skillpacks', 'special_label', 'special_names', 'tools', 'verify_claims', 'workspaces'):
    try:
        globals()[_n] = getattr(_srv, _n)
    except AttributeError:
        pass

class _AppObjectProxy:
    """app store'ları için geç bağlanan vekil (testler yeniden bağlayabilir)."""

    def __init__(self, name: str) -> None:
        object.__setattr__(self, "_app_name", name)

    def _target(self):
        return getattr(_srv, self._app_name)

    def __getattr__(self, item):
        return getattr(self._target(), item)

    def __setattr__(self, item, value):
        setattr(self._target(), item, value)

    def __call__(self, *a, **kw):
        return self._target()(*a, **kw)

    def __iter__(self):
        return iter(self._target())

    def __len__(self):
        return len(self._target())

    def __bool__(self):
        return bool(self._target())

    def __getitem__(self, key):
        return self._target()[key]

    def __setitem__(self, key, value):
        self._target()[key] = value

class _PendingToolsProxy:
    """app._pending_tools bağlantısının yeniden bağlanmasına dayanıklı vekil."""

    def _list(self):
        lst = getattr(_srv, "_pending_tools", None)
        return lst if isinstance(lst, list) else []

    def __iter__(self):
        return iter(self._list())

    def __len__(self):
        return len(self._list())

    def __bool__(self):
        return bool(self._list())

    def __getitem__(self, key):
        return self._list()[key]

    def __setitem__(self, key, value):
        self._list()[key] = value

    def append(self, item):
        self._list().append(item)

    def extend(self, items):
        self._list().extend(items)

    def pop(self, *a):
        return self._list().pop(*a)

    def clear(self):
        self._list().clear()

    def copy(self):
        return list(self._list())

    def index(self, *a):
        return self._list().index(*a)

    def count(self, *a):
        return self._list().count(*a)

    def remove(self, *a):
        return self._list().remove(*a)

    def sort(self, *a, **kw):
        return self._list().sort(*a, **kw)

from ._impl_helpers import (  # noqa: F401
    _DEFAULT_CONV_ID, _REM_MUT_STRIP_RE, _RULES_CACHE,
    _compress_history, _eff_ctx_limit, _est_tokens, _format_tool_result_raw,
    _mcp_text, _norm_special, _parse_subtasks, _project_rules,
    _reminder_mutation, _reminder_when, _req_mode_token,
    _resolve_conv_id, _rule_reply, _sources_from_result,
    _split_first_arg, _verify_python,
)
from ._impl_tools import (  # noqa: F401
    _escalation_candidates, _escalation_target, _format_tool_result,
    _mcp_invoke, _mcp_missing, _register_mcp_tools, _route_model,
    _write_guard,
)
from ._impl_intents import (  # noqa: F401
    _SOCIAL_ALIASES, _SOCIAL_PLATFORMS, _WEEKDAY_ABBR, _WEEKDAY_TR,
    _content_post_intent, _dispatch_intent, _hatirlat_command,
    _ruh_command, _schedule_reminder_intent, _social_post_intent,
    _system_install_intent,
)
from . import _impl_team as _impl_team_mod  # noqa: F401
from ._impl_team import (  # noqa: F401
    DEBATE_ROLES, TEAM_ROLES, SwarmIn, TeamIn,
    _run_swarm, _run_team, _swarm_pending_drop, _swarm_pending_take,
    _swarm_plan_card, _swarm_revise, swarm, swarm_stream, team,
    team_stream,
)
# ekip/swarm endpoint'lerini ana router'a bağla — include_router
# lazy _IncludedRouter sardığı için path'ler gizleniyor; route
# objelerini doğrudan taşıyoruz.
router.routes.extend(_impl_team_mod.router.routes)

# linkcheck (/api/linkcheck + SSRF koruması) _impl_linkcheck'te —
# isimler burada yeniden dışa aktarılır (testler _impl.* patch'ler).
from . import _impl_linkcheck as _impl_lc_mod  # noqa: F401,E402
from ._impl_linkcheck import (  # noqa: F401,E402
    _LINKCHECK_CACHE, _LINKCHECK_TTL, _LinkcheckRedirect,
    _linkcheck_blocked_host, _linkcheck_open,
)
router.routes.extend(_impl_lc_mod.router.routes)


# ---------- sohbet ----------

from datetime import datetime, timedelta  # I3: göreli 'N dakika/saat sonra'

from ._impl_toolreply import (  # noqa: F401
    SLASH_COMMANDS, _HELP_TEXT, _run_plan, _sanitize_slash,
    _tool_reply, _why_reply,
)


_NATIVE_UNSUPPORTED_RE = re.compile(
    r"tool_choice|unknown field|unrecognized|not support|"
    r"invalid.{0,20}tool|tools.{0,20}(required|invalid|unknown)",
    re.IGNORECASE)


def _native_unsupported(err: str) -> bool:
    """llama-server tools parametresini reddetti mi?"""
    return bool(_NATIVE_UNSUPPORTED_RE.search(err or ""))


_PLAN_HINT_RE = re.compile(
    r"(dosya|klas[oö]r|proje|kod|test|config|\.py|\.js|\.ts|"
    r"kur|y[uü]kle|sil|yaz|d[uü]zenle|olu[sş]tur|ekle|g[uü]ncelle|"
    r"deploy|refactor|migrate|bağla|bagla|entegrasyon)",
    re.IGNORECASE)


_PLAN_CLAUSE_RE = re.compile(
    r"\s+ve\s+|,|;|\bsonra\b|\bard[ıi]ndan\b|\ba ayr[ıi]ca\b|"
    r"\bson olarak\b", re.IGNORECASE)


def _plan_first_needed(text: str) -> bool:
    """Plan-first tetikleyici: çok adımlı + iş-odaklı istekler.

    İki sinyal birlikte: (a) iş-odaklı anahtar kelime (dosya/kod/
    kur/test...), (b) çok adımlılık — planner.looks_like_plan veya
    've'/virgül/sonra bağlaçlarıyla >=3 parçaya ayrılan cümle."""
    t = text or ""
    if not _PLAN_HINT_RE.search(t):
        return False
    if planner.looks_like_plan(t):
        return True
    clauses = [c for c in _PLAN_CLAUSE_RE.split(t) if c.strip()]
    return len(clauses) >= 3


def _chat_impl_inner(body: ChatIn, on_delta=None, cancel=None,
                     on_event=None):
    """Sohbet akışı: model sunucusu çalışıyorsa ona iletir, değilse
    politika-farkında kural tabanlı yanıt verir.

    on_delta verilirse model içerik deltaları çağrı anında iletilir
    (SSE akışı için). `cancel` bir threading.Event ise N3 akış iptali
    tur/araç sınırlarında nazikçe uygulanır (model süreci öldürülmez)."""
    t0 = time.perf_counter()

    def _should_stop() -> bool:
        return bool(cancel is not None and getattr(cancel, "is_set", lambda: False)())
    _g = _run_guards(body)
    if _g["early"] is not None:
        return _g["early"]
    body = _g["body"]
    req_mode = _g["req_mode"]
    prep_note = _g["prep_note"]
    intent = _g["intent"]
    project_ctx = _g["project_ctx"]

    st = llm.status()
    ost = ollama.status()
    active = _active_model(prefer_chat=True, model_id=body.model)

    # Niyet yönlendirme: auto_route açıksa ve kullanıcı model seçmediyse
    # mesaj içeriğine göre daha uygun GGUF modelini tercih et.
    # Kullanıcı /model ile açıkça seçtiyse (active_model.json) seçimine
    # DOKUNMA — yönlendirme yalnızca otomatik seçimde devreye girer.
    routed_from = None
    if (not body.model and active is not None
            and not _get_active_id()
            and settings.get("models", "auto_route", False)):
        routed = _route_model(body.message,
                              has_image=bool(body.image_path
                                             or body.image_paths))
        if routed is not None and routed.id != active.id:
            routed_from = active.name
            active = routed
            journal.append("model",
                           f"Oto-yönlendirme: {routed_from} → {active.name}",
                           data={"message": body.message[:120]})

    _ctx = _build_ctx(body, active, prep_note=prep_note)
    messages = _ctx["messages"]
    proj_root = _ctx["proj_root"]
    _mem_used = _ctx["_mem_used"]
    collected_sources = _ctx["collected_sources"]
    used_tools = _ctx["used_tools"]
    touched_files = _ctx["touched_files"]
    agent_artifacts = _ctx["agent_artifacts"]
    _procedure = _ctx.get("procedure")

    if getattr(body, "resume_run_id", None):
        _prog = ""
        try:
            _old = agentruns.runs.get(body.resume_run_id)
            _prog = agentruns.resume_note(_old)
        except Exception:
            pass
        messages.append({"role": "user", "content":
            "[SİSTEM: Bu çalışma önceki bir oturumda kesintiye uğrayıp "
            "otomatik devam ettiriliyor. Kullanıcının orijinal isteği "
            "yukarıdaki mesajda; dosya/komut durumunu kontrol et, "
            "tamamlanan adımları tekrarlama, eksik kalanları bitir."
            + _prog + "]"})

    # Görsel(ler) eklendiyse son kullanıcı mesajını çok parçalı içeriğe çevir
    img_paths = []
    for p in ([body.image_path] if body.image_path else []) + \
            list(body.image_paths or []):
        if p and p not in img_paths:
            img_paths.append(p)
    img_paths = img_paths[:4]
    # Doğal dil video analizi: "...video.mp4 analiz et" → kareleri otomatik
    # çıkarıp son kullanıcı mesajına vision girdisi olarak ekle.
    if len(img_paths) < 4:
        vp = _video_intent_path(body.message)
        if vp is not None:
            frames = _extract_video_frames(vp, count=4)
            if frames:
                img_paths = (img_paths + [str(f) for f in frames])[:4]
                note = (f"[Otomatik video analizi] '{vp.name}' "
                        f"videosundan {len(frames)} kare çıkarıldı — "
                        "kareleri analiz edip videoyu özetle.")
                for m in reversed(messages):
                    if m.get("role") == "user":
                        m["content"] = note + "\n\n" + str(
                            m.get("content") or "")
                        break
                else:
                    messages.append({"role": "user", "content": note})
                journal.append("media",
                               f"Video intent: {vp.name} → {len(frames)} kare",
                               data={"path": str(vp)})
    if img_paths:
        import base64
        parts = []
        for ip in img_paths:
            img = Path(ip)
            if not img.exists():
                raise HTTPException(404, f"Görsel bulunamadı: {ip}")
            mime = {".png": "image/png", ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg", ".webp": "image/webp",
                    ".gif": "image/gif"}.get(img.suffix.lower(),
                                             "image/png")
            b64 = base64.b64encode(img.read_bytes()).decode()
            parts.append({"type": "image_url",
                          "image_url": {"url": f"data:{mime};base64,{b64}"}})
        for m in reversed(messages):
            if m.get("role") == "user":
                m["content"] = ([{"type": "text", "text": m["content"]}]
                                + parts)
                break

    # Faz 18 — araştırma modu: "araştır X" istekleri araştırmacı
    # persona + genişletilmiş tur limitiyle çok-kaynaklı sentez yapar.
    research_mode = _research_query(body.message)
    # "araştır X'i ve işle/kaydet" — sentez bitince bilgi tabanına
    # (vectormem) otomatik işlenir; aksi halde kullanıcıya sorulur.
    _low_msg = re.sub(r"[^a-z0-9çğıöşü ]", " ",
                      (body.message or "").lower())
    _research_save = bool(research_mode and re.search(
        r"kaydet|işle|isle|basa|not et|hatırla|hatirla|kayit",
        _low_msg))
    _rounds = 9 if research_mode else MAX_TOOL_ROUNDS
    if research_mode:
        messages.append({"role": "user", "content":
            "[ARAŞTIRMA GÖREVİ] Kullanıcı bir konunun araştırılmasını "
            "istedi. Şu adımları izle:\n"
            "1) Konuyu 3-5 alt soruya böl.\n"
            "2) Her alt soru için web_search ile kaynak bul; en iyi "
            "2-3 sayfayı fetch_url ile oku (en fazla ~6 araç çağrısı).\n"
            "3) Bulguları sentezle: madde madde bulgular + her "
            "bulgunun kaynağı + genel güven notu (tek kaynak mı, çok "
            "mu?). Uydurma bilgi ekleme; okuyamadığın şeyi "
            "'doğrulanamadı' diye işaretle.\n"
            "4) Sonunda 'Bunu notlara/projeye uygulamamı ister misin?' "
            "diye sor — onaysız dosya yazma."})
        journal.append("research", f"Araştırma isteği: {research_mode}",
                       data={"topic": research_mode})

    # Kalıcı çalışma kaydı — süreç beklenmedik ölürse (elektrik,
    # çökme) kayıt 'running' kalır; açılışta recover() 'interrupted'
    # yapar ve app.py otomatik devam ettirir.
    _ar = agentruns.runs.begin(
        body.message, project_id=body.project_id,
        conversation_id=body.conversation_id, model=body.model,
        resume_of=getattr(body, "resume_run_id", None),
        kind=getattr(body, "run_kind", None) or "chat")

    def _ar_finish(ok: bool = True, meta: dict | None = None) -> None:
        try:
            agentruns.runs.finish(_ar["id"], ok=ok, meta=meta)
            # Panel canlılığı — run bitişi journal'a düşer, SSE
            # 'isler' bölümünü tazeler.
            journal.append(
                "agent",
                f"Ajan çalışması {'bitti' if ok else 'başarısız'}: "
                f"{(_ar.get('message') or '')[:80]}",
                data={"run_id": _ar["id"], "status": "done" if ok
                      else "failed", "domain": "isler"})
            if ok:
                # Prosedürel bellek — başarılı çalışma şablon olarak
                # saklanır; benzer isteklerde recall_note ile hatırlanır.
                _run = agentruns.runs.get(_ar["id"])
                procedures.maybe_from_run(_run)
                # Niyet grafı — proje↔araç + mesaj varlık kenarları
                intent_graph.observe_run(_run)
        except Exception:
            pass

    # Ajan tur ilerlemesini durum satırına yansıt (tüm backend'lerde ortak)
    _llm_label = {"name": "model"}
    _llm_meta = {"reasoning": ""}

    _bk = _run_backends({
        "body": body, "messages": messages, "active": active,
        "on_delta": on_delta, "_llm_meta": _llm_meta,
        "_llm_label": _llm_label, "_should_stop": _should_stop,
        "_rounds": _rounds,
        "collected_sources": collected_sources,
        "used_tools": used_tools, "touched_files": touched_files,
        "agent_artifacts": agent_artifacts,
        "_ar": _ar, "_ar_finish": _ar_finish,
        "on_event": on_event,
        "img_paths": img_paths, "project_ctx": project_ctx,
        "ost": ost, "st": st})
    if _bk.get("early") is not None:
        return _bk["early"]
    agent = _bk["agent"]
    reply, used = _bk["reply"], _bk["used"]
    _review_call = _bk["review_call"]
    active = _bk["active"]
    t_load_ms = _bk["t_load_ms"]
    vision_note = _bk["vision_note"]

    # FAZ 3 telemetri — yetenek önerisinin isabeti: önerilen araç
    # gerçekten çağrıldı mı? eval_capability.py bu kayıtları okur.
    try:
        _sug_names = [s.get("name") for s in _ctx.get("_cap_suggest") or []]
        if _sug_names:
            _called = {str(t) for t in used_tools}
            _hit = [n for n in _sug_names if n in _called]
            journal.append(
                "system", "Yetenek önerisi",
                data={"suggested": _sug_names, "called": sorted(_called),
                      "hit": bool(_hit), "hits": _hit,
                      "message": body.message[:160]})
    except Exception:  # noqa: BLE001 — telemetri opsiyonel
        pass

    _fin = _finish_turn(
        body=body, active=active, messages=messages, reply=reply,
        used=used, review_call=_review_call,
        agent=agent,
        vision_note=vision_note, llm_meta=_llm_meta,
        research_mode=research_mode,
        collected_sources=collected_sources, used_tools=used_tools,
        proj_root=proj_root, intent=intent, req_mode=req_mode,
        t0=t0, ar_finish=_ar_finish, mem_used=_mem_used)
    reply = _fin["reply"]

    # Araştırma + kaydet: sentez doğrudan bilgi tabanına işlenir.
    if research_mode and _research_save:
        try:
            from marjio.core import ingest as _ing  # noqa: PLC0415
            _ing.ingest_text(reply[:9000],
                             title=f"Araştırma: {research_mode}",
                             source="research")
            reply += ("\n\n_📚 Bulgular bilgi tabanına işlendi — "
                      "sonraki sorularında hatırlanacak._")
        except Exception:  # noqa: BLE001
            pass

    # Otomatik worktree önerisi — tur ≥3 ayrı dosyaya yazdıysa ve
    # karakter Mimar+ ise yanıt sonuna izolasyon notu düşülür.
    try:
        if len(touched_files) >= 3:
            from marjio.core import character as _ch  # noqa: PLC0415
            if int(_ch.level_info().get("level_idx") or 0) >= 3:
                reply += ("\n\n_💡 Bu tur birden çok dosyaya dokundu "
                          "— istersen `/wt` ile izole worktree'de "
                          "çalışırız._")
    except Exception:  # noqa: BLE001
        pass

    return {"reply": reply, "llm": llm.status()["reachable"]
            or used.startswith(("llama.cpp", "ollama")),
            "mode": _fin["eff_mode"], "backend": used,
            "model": active.name if active else None,
            "routed_from": routed_from,
            "elapsed_ms": _fin["elapsed_ms"],
            "ctx_used": _fin["ctx_used"], "ctx_limit": _fin["ctx_limit"],
            "sources": collected_sources[:12],
            "memories": _mem_used[:4],
            "artifacts": agent_artifacts[:8],
            "thinking": _fin["thinking"],
            "load_ms": t_load_ms,
            "tools": _fin["tools"],
            "run_id": _ar.get("id"),
            "steps": _fin["steps"], "timeline": _fin["timeline"],
            "report": _fin["report"],
            "unparsed_tool_blocks": _fin["unparsed_tool_blocks"],
            "unparsed_tool_hint": _fin["unparsed_tool_hint"],
            # PLAN-3.0 Faz 1 — Error Radar: tur sağlık skoru
            "health": _fin["health"],
            "trace": _fin["trace"],
            "stopped": bool(_fin["agent"].get("stopped")),
            "checkpoint": _fin["checkpoint"],
            "checkpoint_task": (body.message[:160]
                               if _fin["checkpoint"] else None),
            "needs_input": bool(_fin["agent"].get("needs_input")),
            "procedure": _procedure,
            "character": ({"level": _fin["char_level"],
                           "leveled": _fin["char_leveled"]}
                          if _fin["char_level"] else None)}

def _persist_chat(body: ChatIn, res: dict) -> dict:
    """Her sohbet turunu (model veya deterministik) konuşma arşivine,
    FTS'e ve proje hafızasına yazar; conversation_id'yi sonuca ekler."""
    try:
        conv_id = res.get("conversation_id") or _resolve_conv_id(body)
        res["conversation_id"] = conv_id
        conversations.append(conv_id, "user", body.message)
        # Niyet grafı — mesajdaki varlık eş-oluşumları kenar olarak
        # öğrenilir (prosedürel bellekten bağımsız, her turda).
        try:
            intent_graph.observe(body.message,
                                 project_id=body.project_id)
        except Exception:
            pass
        try:
            from marjio.core import userprofile  # noqa: PLC0415
            userprofile.observe(body.message)
        except Exception:  # noqa: BLE001 — profil opsiyonel
            pass
        srcs = (res.get("sources") or [])[:12]
        _meta = {"sources": srcs} if srcs else {}
        _tools = res.get("tools") or []
        if _tools:
            _meta["tools"] = _tools
        if res.get("artifacts"):
            _meta["artifacts"] = res["artifacts"][:8]
        if res.get("procedure"):
            _meta["procedure"] = res["procedure"]
        # N2/O1/O2/O4 — provenance, adım zaman çizelgesi ve sonuç raporu
        for _k in ("run_id", "steps", "timeline", "report", "stopped",
                   "memories", "ctx_used", "ctx_limit", "health"):
            if res.get(_k):
                _meta[_k] = res[_k]
        # PLAN-3.0 Faz 4.1 — karar izi: ajan turu tam trace taşır;
        # deterministik/arac turlarında backend'den minimal iz kurulur
        # ki `/neden` her turda bir şey gösterebilsin.
        _tr = res.get("trace")
        if not _tr and res.get("backend"):
            _tr = {"route": str(res.get("backend")),
                   "tools": res.get("tools") or []}
        if _tr:
            _meta["trace"] = _tr
        # R2 — bozuk tool bloğu sayısı arşivde de kalsın (sonraki turlarda
        # bir kezlik ipucu tekrar verilmesin diye kullanılır).
        if res.get("unparsed_tool_blocks"):
            _meta["unparsed_tool_blocks"] = res["unparsed_tool_blocks"]
        if res.get("checkpoint_task"):
            _ck = {"task": res["checkpoint_task"]}
            if body.project_id:
                try:
                    _pr = workspaces.get(body.project_id) or {}
                    _ck["project"] = _pr.get("name") or body.project_id
                except Exception:  # noqa: BLE001
                    _ck["project"] = body.project_id
            # Kaçıncı devam olduğunu UI'a taşı — rozet "2. devam"
            # gösterebilir, kullanıcı tekrarlı kesintiyi görür.
            try:
                _rn = agentruns.runs.get(res.get("run_id") or "")
                if _rn and _rn.get("resume_count"):
                    _ck["resumes"] = int(_rn["resume_count"])
            except Exception:  # noqa: BLE001
                pass
            _meta["checkpoint"] = _ck
        # 2.3.5 — modelin uydurduğu slash komutlarını temizle
        if "/" in (res.get("reply") or ""):
            res["reply"] = _sanitize_slash(res["reply"])
        reply = (res.get("reply") or "")[:2000]
        # Tekrar koruması: model aynı yanıtı (özellikle aynı uicard'ı)
        # üst üste üretirse arşive not düşülür — kullanıcıya canlı
        # yanıtta bir şey eklenmez, sadece geçmiş işaretlenir.
        try:
            conv = conversations.get(conv_id) or {}
            msgs = conv.get("messages") or []
            last_a = next((m.get("content", "") for m in
                           reversed(msgs)
                           if m.get("role") == "assistant"), "")
            if reply.strip() and reply.strip() == last_a.strip():
                reply += ("\n\n⚠ _Not: Bu yanıt bir öncekiyle aynı — "
                          "model tekrar etti._")
                _meta["repeated"] = True
        except Exception:
            pass
        conversations.append(conv_id, "assistant", reply,
                              meta=_meta or None)
        # PLAN-3.0 Faz 1 — sağlıksız turlar journal'a işaretlenir
        try:
            _hl = (res.get("health") or {}).get("level")
            if _hl in ("warn", "bad"):
                journal.append("health", "Sağlıksız tur",
                               data={"level": _hl,
                                     "score": res["health"].get("score"),
                                     "reasons": res["health"].get("reasons"),
                                     "conversation_id": conv_id})
                # PLAN-3.0 Faz 2.4 — üst üste sağlıksız turlar hata
                # örüntüsü sayılır; journal'a ayrıca işaretlenir.
                try:
                    _assist = [m for m in
                               (conversations.get(conv_id) or {})
                               .get("messages") or []
                               if m.get("role") == "assistant"]
                    # listenin son elemanı bu tur — örüntü için bir
                    # önceki sağlıksız turla karşılaştır
                    _prev_h = ((_assist[-2].get("meta") or {})
                               .get("health") or {}) \
                        if len(_assist) >= 2 else {}
                    if _prev_h.get("level") in ("warn", "bad"):
                        journal.append(
                            "error_pattern",
                            "Üst üste sağlıksız turlar — hata örüntüsü",
                            data={"conversation_id": conv_id,
                                  "prev": _prev_h.get("level"),
                                  "cur": _hl})
                except Exception:
                    pass
        except Exception:
            pass
        # Çapraz sohbet hatırlaması — kullanıcı+asistan mesaj çiftini
        # vektör indeksine al; "geçen sefer ne konuşmuştuk" soruları
        # artık sohbetler arası da cevaplanabilir. Arka plan — embed
        # maliyeti yanıtı bloklamaz.
        try:
            from marjio.core import vectormem as _vm2  # noqa: PLC0415
            import hashlib as _hl
            _ref = "chat:" + conv_id + ":" + _hl.md5(
                (body.message + "|" + reply).encode(
                    "utf-8", "ignore")).hexdigest()[:12]
            # Mesaj-bazlı temizlik için kararlı bağ: mesaj ts'leri
            # (index'ler silme/kırpmada kayar; ts sabittir).
            _vm_extra = {"conv_id": conv_id}
            try:
                _cm = (conversations.get(conv_id) or {}).get(
                    "messages") or []
                if len(_cm) >= 2:
                    _u = next((m for m in reversed(_cm[:-1])
                               if m.get("role") == "user"), None)
                    if _u is not None:
                        _vm_extra["u_ts"] = _u.get("ts")
                        _vm_extra["a_ts"] = _cm[-1].get("ts")
            except Exception:
                pass
            _vm2.index_async(
                "chat",
                f"Kullanıcı: {body.message[:400]}\n"
                f"Marjio: {reply[:800]}",
                project_id=body.project_id or "", ref=_ref,
                extra=_vm_extra)
        except Exception:  # noqa: BLE001 — indeksleme opsiyonel
            pass
        # Sohbet digest'i — her ~10 mesajda segment özeti
        # kind="chat_digest" olarak vektör indeksine düşer; uzun
        # konuşmalar "geçen sefer ne istedin" sorularına tek parça
        # cevap verir (deterministik, LLM'siz).
        try:
            from marjio.core import convrecall as _cr  # noqa: PLC0415
            _cr.rollup_if_due(
                conv_id,
                (conversations.get(conv_id) or {}).get("messages")
                or [], body.project_id or "")
        except Exception:  # noqa: BLE001
            pass
        if body.project_id:
            memory.remember(
                body.project_id, "note",
                f"Kullanıcı: {body.message}\n"
                f"Marjio: {(res.get('reply') or '')[:500]}",
                source="chat", tags=[f"conv:{conv_id}"])
    except Exception:
        pass
    return res

def _chat_impl(body: ChatIn, on_delta=None, cancel=None, on_event=None):
    """Proje kapsamı — tur boyunca journal.append çağrılarına
    data.project_id enjekte edilir (sağlık skoru/pulse/sıcak dosya
    bunları sayar)."""
    from marjio.core.journal import project_scope as _ps
    with _ps(getattr(body, "project_id", None)):
        return _chat_impl_inner(body, on_delta=on_delta, cancel=cancel,
                                on_event=on_event)

def _honest_error(e: Exception) -> dict:
    """P4 — hata mesajında neden + kullanıcının yapabileceği şey."""
    reason = str(e)[:300]
    low = reason.lower()
    if "disk" in low or "space" in low or "enum" in low and "no space" in low:
        action = "Diskte yer açıp yeniden dene (Ayarlar › Yedekleme)."
    elif "model" in low or "llama" in low or "connection" in low:
        action = "Modelin hazır olduğundan emin ol; Ayarlar › Modeller'i kontrol et."
    elif "permission" in low or "access" in low or "yetki" in low:
        action = "Dosya iznini veya yetki modunu kontrol et (/mod kisitli)."
    else:
        action = "İşlemi tekrar dene; sürekli olursa günlüğü (/gunluk) kontrol et."
    return {"reply": f"⚠️ Bir hata oluştu: {reason}\n\n**Ne yapmalısın:** {action}",
            "llm": False, "backend": "hata", "ok": False,
            "error": {"reason": reason, "action": action}}

@router.post("/api/chat")
def chat(body: ChatIn):
    tok = _req_mode_token(body)
    try:
        return _persist_chat(body, _srv._chat_impl(body))
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 — P4: dürüst hata kartı
        return _honest_error(e)
    finally:
        if tok is not None:
            _tools_mod.REQUEST_MODE.reset(tok)

# N3 — aktif SSE akışları ve iptal olayları (stream_id → threading.Event)
_STREAM_LOCK = threading.Lock()
_STREAMS: dict[str, threading.Event] = {}

class StopIn(BaseModel):
    stream_id: str = ""

@router.post("/api/chat/stop")
def chat_stop(body: StopIn):
    """N3 — çalışan akışı tur/araç sınırında durdurur.

    Model süreci öldürülmez (AGENTS.md: tek backend kuralı); yalnızca
    isteğe özel iptal bayrağı kurulur ve istemci SSE'yi kapatır.
    """
    sid = (body.stream_id or "").strip()
    with _STREAM_LOCK:
        ev = _STREAMS.get(sid)
        if ev is None:
            return {"ok": False, "stream_id": sid,
                    "message": "Aktif akış bulunamadı"}
        ev.set()
    return {"ok": True, "stream_id": sid, "stopping": True,
            "message": "Akış durduruluyor…"}

@router.post("/api/chat/stream")
def chat_stream(body: ChatIn):
    """Aynı sohbet akışı; model çıktısı SSE `data:` JSON satırlarıyla akar.

    Her satır {"delta": "..."} veya {"done": true, "payload": {...}}
    içerir. Ajan turu/araç çağrıları şeffaf çalışır; istemci delta'ları
    canlı gösterir, done geldiğinde tam yanıtı yeniden işler.
    """
    import uuid as _uuid

    q: queue.Queue = queue.Queue()
    stream_id = _uuid.uuid4().hex[:12]
    cancel = threading.Event()
    with _STREAM_LOCK:
        _STREAMS[stream_id] = cancel

    def emit(obj):
        q.put(json.dumps(obj, ensure_ascii=False))

    emit({"start": True, "stream_id": stream_id})

    def worker():
        tok = _req_mode_token(body)
        try:
            res = _srv._chat_impl(
                body, on_delta=lambda c: emit({"delta": c}),
                on_event=lambda ev: emit({"step": ev}),
                cancel=cancel)
            if cancel.is_set():
                res["stopped"] = True
                res["reply"] = (res.get("reply") or "") + \
                    "\n\n_(İş durduruldu — kaldığın yerden devam edebilirsin.)_"
            emit({"done": True,
                  "payload": _persist_chat(body, res)})
        except Exception as e:  # noqa: BLE001 — akış sınırı: hatayı yanıta çevir
            # P4 — dürüst hata: neden + kullanıcının yapabileceği şey.
            _payload = _honest_error(e)
            _emit_err = {"type": "error", **_payload["error"]}
            emit(_emit_err)
            _payload["mode"] = engine.mode.value
            _payload["error"] = _emit_err
            emit({"done": True, "payload": _payload})
        finally:
            if tok is not None:
                _tools_mod.REQUEST_MODE.reset(tok)
            with _STREAM_LOCK:
                _STREAMS.pop(stream_id, None)

    threading.Thread(target=worker, daemon=True).start()

    def gen():
        # Keepalive: model yüklemesi/uzun ajan turu sessiz geçebilir —
        # 15sn'de bir ping basılmazsa istemci akışın öldüğünü anlayamaz
        # ve gönderi kuyruğu sonsuza dek bekler.
        while True:
            try:
                payload = q.get(timeout=15)
            except queue.Empty:
                yield 'data: {"type":"ping"}\n\n'
                continue
            yield f"data: {payload}\n\n"
            try:
                if json.loads(payload).get("done"):
                    break
            except json.JSONDecodeError:
                continue

    return StreamingResponse(gen(), media_type="text/event-stream")

# Late-binding: testler bu app store'larını yeniden bağlayabilir.
# Üstteki import-anı kopyası anlık görüntü olmasın.
for _store_name in ("journal", "memory", "workspaces", "models",
                    "reminders", "settings", "tools", "conversations",
                    "persona", "agentruns", "customtools", "skillpacks",
                    "planner", "llm", "ollama", "media",
                    "_mcp", "_clipboard", "_watchfolders", "_tools_mod"):
    globals()[_store_name] = _AppObjectProxy(_store_name)
_pending_tools = _PendingToolsProxy()

