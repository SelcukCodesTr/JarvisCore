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
from marjio.core.toolschemas import openai_tools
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


def _chat_impl(body: ChatIn, on_delta=None, cancel=None):
    """Sohbet akışı: model sunucusu çalışıyorsa ona iletir, değilse
    politika-farkında kural tabanlı yanıt verir.

    on_delta verilirse model içerik deltaları çağrı anında iletilir
    (SSE akışı için). `cancel` bir threading.Event ise N3 akış iptali
    tur/araç sınırlarında nazikçe uygulanır (model süreci öldürülmez)."""
    t0 = time.perf_counter()

    def _should_stop() -> bool:
        return bool(cancel is not None and getattr(cancel, "is_set", lambda: False)())
    req_mode = None
    if body.mode:
        try:
            req_mode = _mode_enum(body.mode)
        except ValueError:
            raise HTTPException(400, f"Geçersiz mod: {body.mode}")
    # Not: REQUEST_MODE contextvar'ı endpoint sarmalayıcılarında
    # set/reset edilir (chat/chat_stream) — burada yalnızca etkin
    # mod değeri hesaplanır.

    project_ctx = ""
    if body.project_id:
        p = workspaces.get(body.project_id)
        if p:
            project_ctx = f" [proje: {p['name']}]"

    # `/derin <mesaj>` — bu isteği derin profile sahip GGUF modeline zorla
    dm = re.match(r"(?i)^/derin\s+(.+)$", body.message.strip(), re.DOTALL)
    if dm:
        deep = next((m for m in models.all(enabled_only=True)
                     if m.backend == "gguf" and m.profile == "derin"),
                    None)
        if deep is None:
            return {"reply": "Envanterde 'derin' profilli GGUF model yok "
                             "(örn. Ornith-122B).",
                    "llm": False, "mode": engine.mode.value,
                    "backend": "orchestrator"}
        journal.append("model", f"/derin → {deep.name}",
                       data={"message": dm.group(1)[:120]})
        body = body.model_copy(update={
            "message": dm.group(1).strip(), "model": deep.id})

    # /ajan <rol> <görev> — tek subagent profiliyle ajan turu.
    # Mesajı rol talimatıyla sarar; normal model/araç akışı devam eder
    # (swarm'ın tek-ajan karşılığı).
    _aj = body.message.strip()
    if _aj.lower().startswith("/ajan"):
        _ap = _aj.split(None, 2)
        _role_names = ", ".join(
            f"`{k}` ({subagents.name_for(k)})"
            for k in subagents.SUBAGENT_PROFILES)
        if len(_ap) < 3:
            return {"reply": "Kullanım: `/ajan <rol> <görev>`\n"
                    f"Roller: {_role_names}",
                    "backend": "arac", "llm": False,
                    "mode": engine.mode.value}
        _rq = _ap[1].lower()
        _prof = next((k for k in subagents.SUBAGENT_PROFILES
                      if k == _rq or
                      subagents.SUBAGENT_PROFILES[k]["name"].lower()
                      == _rq), None)
        if _prof is None:
            return {"reply": f"Bilinmeyen rol: `{_ap[1]}`\n"
                    f"Roller: {_role_names}",
                    "backend": "arac", "llm": False,
                    "mode": engine.mode.value}
        body = body.model_copy(update={"message":
            f"[AJAN — {subagents.name_for(_prof)}]\n"
            f"{subagents.prompt_for(_prof)}"
            f"{subagents.stack_hint(_ap[2])}\n\n"
            f"Görev:\n{_ap[2]}\n\nBu rolü üstlen; görevi tamamla ve "
            "kısa net sonuç ver."})

    # Slash-komutları araç katmanına gider (model çağrılmaz)
    tool_out = _tool_reply(
        body.message, body.project_id,
        conv_resolver=lambda: _resolve_conv_id(body))
    if tool_out is not None:
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id, "backend": "arac"})
        return {**tool_out, "llm": False, "mode": engine.mode.value}

    # Doğal dil tercih kaydı — "bunu hatırla: X", "unutma: Y",
    # "kuralın olsun: Z" → persona'ya kalıcı 'tercih' olarak yazılır
    # (model çağrılmaz; iki nokta şartı belirsizliği keser).
    _pref_m = re.match(
        r"^\s*(?:bunu\s+)?(?:hat[ıi]rla|unutma|bunu\s+bil|"
        r"kural[ıi]n\s+olsun)\s*[:：]\s*(.+)$",
        body.message.strip(), flags=re.IGNORECASE)
    if _pref_m and len(_pref_m.group(1).strip()) >= 5:
        _ptxt = _pref_m.group(1).strip()[:300]
        persona.learn("user", "tercih", _ptxt)
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id,
                             "backend": "tercih"})
        return {"reply": "Not aldım — kalıcı tercih olarak "
                         f"kaydettim: {_ptxt[:140]}",
                "backend": "arac", "llm": False,
                "mode": engine.mode.value}

    # Çok adımlı istek → orkestra şefi: planla + adım adım çalıştır.
    # (Tek niyetlilerde None döner, akış devam eder.)
    plan_out = (None if body.no_plan
                else _run_plan(body.message, body.project_id))
    if plan_out is not None:
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id,
                             "backend": "orkestra-plani"})
        return {**plan_out, "llm": False, "mode": engine.mode.value}

    # Kural niyet eşleştirici — belirgin eylemleri model beklemeden yakalar
    intent = rule_intent(body.message)
    prep_note = ""
    if intent is not None and intent.get("tool") == "prepare_project":
        # "hazırla/oluştur" isteği: önce projeyi kur, sonra modele brief'i
        # verip devam ettir (açıklama yerine icra bekleniyor).
        path = intent.get("path") or ""
        if not path:
            intent = None
        else:
            name = path.replace("/", "\\").rstrip("\\").split("\\")[-1] or "Proje"
            try:
                proj = _create_project(name.title(), path,
                                       intent.get("brief", ""))
                prep_note = (f"[Sistem: '{name}' projesi '{path}' altında "
                             f"oluşturuldu (id={proj['id']}). Kullanıcının "
                             f"brief'i: {intent.get('brief','')[:400]}. "
                             f"Şimdi brief'i araç çağrılarıyla UYGULA — "
                             f"dosyaları write_file ile yaz, bitince özetle.]")
                body = body.model_copy(update={"project_id": proj["id"]})
                journal.append("chat", body.message[:200],
                               data={"project_id": proj["id"],
                                     "backend": "orkestrator-hazirla"})
            except HTTPException as e:
                return {"reply": f"Proje oluşturulamadı: {e.detail}",
                        "llm": False, "mode": engine.mode.value,
                        "backend": "orchestrator"}
    if intent is not None and intent.get("tool") != "prepare_project":
        out = _dispatch_intent(intent, body.project_id,
                               user_text=body.message)
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id,
                             "backend": "orkestrator-kural",
                             "intent": intent.get("tool")})
        return {**out, "llm": False, "mode": engine.mode.value}

    # Zamansal hatırlama — "dün ne yaptın?" gibi sorular model
    # çağırmadan journal'dan cevaplanır (hızlı + deterministik).
    recall = _temporal_recall(body.message)
    if recall is not None:
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id,
                             "backend": "orkestrator-hatirla"})
        return {**recall, "llm": False, "mode": engine.mode.value}

    # I6 — onay yığını koruması: 2+ bekleyen işlem varken modeli çağırma.
    # Deterministik kısa yönlendirme döner; modelin tek harfli/belirsiz
    # mesajlara ("c") uydurma araç çağrısı üretmesi böylece engellenir.
    # Slash komutları (/onay, /reddet, /hatirlat) yukarıda işlendiği için
    # onay kuyruğunu yönetmek hâlâ mümkün. _pending_tools yalnızca OKUNUR
    # (rebind yapılmaz — test monkeypatch'leri ve exec namespace korunur).
    if len(_pending_tools) >= 2:
        _n_pending = len(_pending_tools)
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id,
                             "backend": "approval-pileup-guard",
                             "pending_count": _n_pending})
        return {"reply": (f"⏳ {_n_pending} işlem onayınızı bekliyor. "
                          "Önce `/onay` yazın (veya **Onayla**ya basın); "
                          "devamını onay sonrası konuşuruz. Vazgeçmek için "
                          "`/reddet`."),
                "llm": False, "mode": engine.mode.value,
                "backend": "approval-pileup-guard",
                "pending_count": _n_pending}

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

    proj_name = None
    proj_root = None
    history: list[dict[str, str]] = []
    mem_ctx = ""
    if body.project_id:
        p = workspaces.get(body.project_id)
        if p:
            proj_name = p["name"]
            proj_root = p.get("root_path")
        # Proje kuralları (AGENTS.md) — model her turda görür
        rules = _project_rules(proj_root)
        if rules:
            mem_ctx = ("[Proje kuralları — AGENTS.md]\n" + rules
                       + ("\n" + mem_ctx if mem_ctx else ""))
        # Proje hafızasından son konuşma notlarını geçmişe çevir
        for e in reversed(memory.recall(body.project_id, limit=8)):
            c = e.get("content", "")
            if c.startswith("Kullanıcı:") and "\nMarjio:" in c:
                u, a = c.split("\nMarjio:", 1)
                history.append({"role": "user",
                                "content": u.replace("Kullanıcı:", "", 1).strip()})
                history.append({"role": "assistant", "content": a.strip()})
        # Karar/tercih kayıtları sistem bağlamına eklenir
        notes = [e["content"][:200] for e in memory.recall(
            body.project_id, kind="decision", limit=5)]
        if notes:
            mem_ctx = "\n".join(f"- {n}" for n in notes)
    else:
        # Sohbet oturumu varsa onun geçmişi; yoksa varsayılan konuşmanın
        # (id'siz mesajlar tek sohbette toplanır — aksi halde her mesaj
        # ayrı konuşma açar ve model bağlamı kopar).
        conv_id = _resolve_conv_id(body)
        _prev_sum = ""
        if conv_id:
            history = conversations.history(conv_id)
            _prev_sum = conversations.get_summary(conv_id)
            # Checkpoint resume: önceki tur araç limitinde yarım
            # kaldıysa "devam et" kaldığı yerden sürdürülsün.
            if not prep_note:
                prep_note = devam_note(
                    body.message,
                    (conversations.get(conv_id) or {}).get("messages"))
        else:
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
        _vm_hits = _vm.search(body.message, k=4,
                              project_id=body.project_id or None)
        if _vm_hits:
            _seen = {e.get("id") for e in memory.recall(
                body.project_id, limit=500)}
            _rel = [h for h in _vm_hits
                    if h.get("ref") not in _seen
                    and h.get("score", 0) > 0.1]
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
                    for h in _rel)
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
                                   and h.get("score", 0) > 0.25][:2]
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

    def _dispatch_text(tc: dict) -> str:
        t = tc.get("tool", "araç")
        used_tools.append(t)
        _activity("tool", f"Araç çalışıyor: {t}")
        try:
            res = _dispatch_intent(tc, body.project_id,
                                   user_text=body.message)
            for s in res.get("sources") or []:
                if s.get("url") and all(
                        x.get("url") != s["url"] for x in collected_sources):
                    collected_sources.append(s)
            for a in res.get("artifacts") or []:
                key = (a.get("type"), a.get("job_id") or a.get("path"))
                if key not in {(x.get("type"),
                                x.get("job_id") or x.get("path"))
                               for x in agent_artifacts}:
                    agent_artifacts.append(a)
            out = res["reply"]
            # Araç çıktısını vektör indeksine al — "geçen sefer pytest'te
            # ne hata vardı" gibi sorgular araç sonuçlarını da bulur.
            # Anlamsız kısa çıktılar atlanır; arka plan, akışı bloklamaz.
            try:
                if len(str(out)) > 60:
                    from marjio.core import vectormem as _vm3  # noqa: PLC0415
                    import hashlib as _hl3  # noqa: PLC0415
                    _vm3.index_async(
                        "tool", f"{t}: {str(out)[:600]}",
                        project_id=body.project_id or "",
                        ref="tool:" + _hl3.md5(
                            (t + "|" + str(out)[:200]).encode(
                                "utf-8", "ignore")).hexdigest()[:12])
            except Exception:  # noqa: BLE001
                pass
            return out
        finally:
            _activity_done("tool")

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
    try:
        _pnote = procedures.recall_note(body.message,
                                        getattr(body, "project_id", None))
        if _pnote:
            rt_lines.append("- " + _pnote)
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
    # PLAN-3.0 Faz 2.3 — son otomatik test koşusu sonucu (30 dk taze)
    try:
        _tnote = testwatch.context_note(proj_root)
        if _tnote:
            rt_lines.append("- " + _tnote)
    except Exception:
        pass
    runtime_ctx = "\n".join(rt_lines)

    try:
        mcp_tools_txt = _mcp.describe_for_prompt()
    except Exception:
        mcp_tools_txt = ""
    # Faz 20 — SKILL.md paketleri: eşleşen beceri talimatları
    # extra_system'e eklenir (pasif bilgi; araçlar yine politika kapılı)
    try:
        _skill_txt = skillpacks.instructions_for(body.message)
    except Exception:
        _skill_txt = ""
    _extra = "\n\n".join(x for x in (mcp_tools_txt, _skill_txt) if x)
    messages = model_messages(body.message, history=history,
                              project_name=proj_name,
                              project_root=proj_root,
                              memory_context=mem_ctx,
                              recent_actions=recent_actions,
                              runtime_context=runtime_ctx,
                              extra_system=_extra or None)
    if prep_note:
        messages.append({"role": "user", "content": prep_note})
    if getattr(body, "resume_run_id", None):
        _prog = ""
        try:
            _old = agentruns.runs.get(body.resume_run_id)
            _steps = (_old or {}).get("progress") or []
            if _steps:
                _prog = ("\nKesintiden önce tamamlanan adımlar "
                         "(tekrar etme — önce durumlarını kontrol et):\n"
                         + "\n".join(
                             f"- {_s.get('tool')}: "
                             f"{str(_s.get('out') or '')[:120]}"
                             for _s in _steps[-10:]))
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
        resume_of=getattr(body, "resume_run_id", None))

    def _ar_finish(ok: bool = True) -> None:
        try:
            agentruns.runs.finish(_ar["id"], ok=ok)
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

    def _agent_event(ev):
        if ev["type"] == "llm":
            _activity("llm", f"Model düşünüyor: {_llm_label['name']} "
                             f"(tur {ev['round']}/{ev['max_rounds']})")
        elif ev["type"] == "retry":
            _activity("llm", f"Model hatası — {ev['attempt']}. deneme, "
                             f"{ev['delay']}sn sonra "
                             f"({str(ev.get('error'))[:60]})")
        elif ev["type"] == "continuation":
            _activity("llm", f"Yanıt kesildi — devam turu "
                             f"{ev['n']}/{ev['max']}")
        elif ev["type"] == "plan":
            _activity("llm", f"Plan hazır: {len(ev.get('steps') or [])} "
                             "adım — uygulanıyor")
        elif ev["type"] == "tool_done":
            # OpenCode step-kayıt deseninin karşılığı: tamamlanan
            # araç adımını çalışmaya yaz — kesintide resume notuna
            # girer, model aynı adımı tekrarlamaz.
            try:
                agentruns.runs.progress(
                    _ar["id"], tool=str(ev.get("tool") or ""),
                    out=str(ev.get("output") or "")[:200],
                    round_no=ev.get("round"),
                    duration_ms=int(ev.get("duration_ms") or 0),
                    started_ts=time.time())
            except Exception:
                pass

    def _overflow_retry(agent: dict, retry_fn) -> dict:
        """Context taşmasında ajan mesajlarını sıkıştırıp bir kez dener.

        OpenCode'un recoverOverflow deseninin karşılığı: model
        'context too long' dönerse geçmişi yerinde sıkıştırır
        (compress_agent_messages) ve ajan döngüsünü yeniden koşturur.
        """
        if not agent.get("context_overflow"):
            return agent
        if not compress_agent_messages(messages):
            return agent
        try:
            journal.append("system",
                           "Bağlam taşması: ajan mesajları sıkıştırılıp "
                           "yeniden başlatıldı")
        except Exception:
            pass
        _activity("llm", "Bağlam taşması — geçmiş sıkıştırılıyor, "
                         "ajan yeniden deneniyor")
        try:
            return retry_fn()
        finally:
            _activity_done("llm")

    # 1) Etkin gguf modeli → llama.cpp (gerekirse ihtiyaç halinde yükle)
    t_load_ms = 0
    vision_note = ""
    # Harici litellm modeli ayarlıysa sohbet çağrılarını o üstlenir —
    # yerel model envanterden bağımsız çalışır (API ücreti sağlayıcıda).
    ext_model = str(settings.get("models", "external_chat_model", "")
                    or "").strip()
    ext_base = str(settings.get("models", "external_api_base", "")
                   or "").strip() or None
    if ext_model:
        from marjio.core import extllm as _extllm  # noqa: PLC0415

        def _ext_call(msgs):
            _activity("llm", f"Harici model: {ext_model}")
            try:
                txt = _extllm.complete(
                    ext_model, msgs, api_base=ext_base,
                    max_tokens=4096, temperature=0.3)
                return {"text": txt or "(boş yanıt)"}
            except Exception as e:  # noqa: BLE001
                return {"error": str(e)[:200],
                        "text": f"Model hatası: {e}"}
            finally:
                _activity_done("llm")

        agent = _overflow_retry(
            run_agent(messages, _ext_call, _dispatch_text,
                      max_rounds=_rounds, on_event=_agent_event,
                      final_tools={"ask_user"}, should_stop=_should_stop),
            lambda: run_agent(messages, _ext_call, _dispatch_text,
                              max_rounds=_rounds, on_event=_agent_event,
                              final_tools={"ask_user"}, should_stop=_should_stop))
        reply, used = agent["reply"], f"extllm:{ext_model}"
        if agent.get("tool_calls"):
            used += f"+{agent['tool_calls']}arac"
        _review_call = lambda msgs: _extllm.complete(
            ext_model, msgs, api_base=ext_base, max_tokens=2048,
            temperature=0.2) or ""
    # 2) Etkin gguf modeli → llama.cpp (gerekirse ihtiyaç halinde yükle)
    elif active is not None and active.backend == "gguf":
        extra = _vision_args(active.path)
        if img_paths and not extra:
            # Görsel eklendi ama aktif model mmproj'suz — envanterde
            # vision destekli başka model varsa otomatik ona geç.
            alt = next((r for r in models.all(enabled_only=True)
                        if r.backend == "gguf" and r.id != active.id
                        and _vision_args(r.path)), None)
            if alt is not None:
                vision_note = (f"_Not: '{active.name}' görsel desteklemediği "
                               f"için bu yanıt **{alt.name}** ile üretildi._\n\n")
                active = alt
                extra = _vision_args(active.path)
            else:
                _ar_finish(False)
                return {"reply": f"'{active.name}' görsel desteklemiyor "
                                 "(mmproj dosyası yok) ve envanterde "
                                 "vision destekli başka model yok. "
                                 "Qwen3-VL veya Gemma-3 indirin/seçin.",
                        "backend": "llama.cpp",
                        "llm": False, "mode": engine.mode.value}
        fit_warn = _model_fit_warning(active)
        if fit_warn:
            _ar_finish(False)
            return {"reply": f"Model yüklenemedi: {fit_warn}",
                    "llm": False, "mode": engine.mode.value,
                    "backend": "llama.cpp-hata"}
        _llm_label["name"] = active.name

        # Native function calling: şemalar gönderilir; sunucu
        # desteklemiyorsa (payload hatası) oturum boyunca metin
        # protokolüne düşülür — TOOL_CONTRACT zaten sistemde.
        _native_on = [bool(settings.get("models", "native_tools", True))]

        def _llm_call(msgs, tools=None):
            _activity("llm", f"Model düşünüyor: {active.name}")
            _t_call = time.perf_counter()
            _call_ok = False
            try:
                use_tools = tools if _native_on[0] else None
                if on_delta is not None:
                    parts = []
                    finish = ""
                    tcs_raw: list = []
                    for ch in llm.chat_stream(msgs, tools=use_tools):
                        if ch.startswith("\x00THINK\x00"):
                            _llm_meta["reasoning"] += ch[8:]
                            continue
                        if ch.startswith("\x00FINISH\x00"):
                            finish = ch[9:]
                            continue
                        if ch.startswith("\x00TOOLS\x00"):
                            try:
                                tcs_raw = json.loads(ch[8:])
                            except Exception:
                                tcs_raw = []
                            continue
                        parts.append(ch)
                        on_delta(ch)
                    _call_ok = True
                    return {"text": "".join(parts),
                            "finish_reason": finish or None,
                            "tool_calls": tcs_raw}
                r = llm.chat(msgs, tools=use_tools)
                _llm_meta["reasoning"] = r.get("reasoning", "")
                _call_ok = bool(r["ok"])
                if r["ok"]:
                    return {"text": r["reply"],
                            "finish_reason": r.get("finish_reason"),
                            "tool_calls": r.get("tool_calls") or []}
                err = str(r.get("error") or "bilinmeyen hata")
                if use_tools and _native_unsupported(err):
                    _native_on[0] = False
                    journal.append(
                        "model",
                        "Native tools desteklenmiyor — metin "
                        "protokolüne düşüldü")
                    return _llm_call(msgs)   # tools'suz tek seferlik
                return {"error": err,
                        "text": f"Model hatası: {err}"}
            finally:
                _activity_done("llm")
                try:
                    from marjio.core.routing import routing as _rt
                    _rt.set_health(getattr(active, "id", None)
                                   or active.name, _call_ok,
                                   (time.perf_counter() - _t_call) * 1000)
                except Exception:
                    pass

        _plan_done = [False]

        def _run_gguf(model_rec):
            """Bir GGUF modelini yükle + ajan döngüsünü çalıştır."""
            nonlocal active
            active = model_rec
            _llm_label["name"] = model_rec.name
            _activity("model", f"Model yükleniyor: {model_rec.name} "
                               "(~birkaç dakika sürebilir)")
            t_ens = time.perf_counter()
            _la = _load_args(model_rec.path,
                             ctx_override=getattr(model_rec, "ctx_size", 0)
                             or None)
            try:
                ens = llm.ensure_model(
                    model_rec.path,
                    n_gpu_layers=_la["n_gpu_layers"],
                    ctx_size=_la["ctx_size"],
                    extra_args=_la["extra_args"])
            finally:
                _activity_done("model")
            load_ms = int((time.perf_counter() - t_ens) * 1000)
            if not ens.get("ok"):
                return {"reply": f"Model yüklenemedi: {ens.get('error')}",
                        "final": False, "tool_calls": 0,
                        "load_ms": load_ms, "load_failed": True}
            journal.append("model",
                           f"Model yüklendi (on-demand): {model_rec.name}",
                           data={"model_id": model_rec.id, "ensure": ens})
            # Faz 2 — plan-first: çok adımlı iş isteklerinde ajana
            # başlamadan önce tek bir plan turu atılır; çıkan plan
            # bağlama not olarak eklenir (adım-adım + doğrulama
            # talimatıyla). Plan üretilemezse normal akış sürer.
            # _plan_done: eskalasyon/overflow retry'da tekrar plan
            # atılmaz.
            if (not _plan_done[0]
                    and settings.get("chat", "plan_first", True)
                    and _plan_first_needed(body.message)):
                _plan_done[0] = True
                try:
                    pres = _llm_call([
                        {"role": "system", "content":
                         "Sen bir planlayıcısın. Kullanıcının isteğini "
                         "3-6 somut, sıralı adıma böl. Her satıra '1) ...' "
                         "formatında yaz; numaralı liste dışında hiçbir "
                         "şey yazma. Araç kullanma, sadece planı ver."},
                        {"role": "user", "content": body.message}])
                    ptext = (pres.get("text") or "").strip()
                    steps = [l.strip() for l in ptext.splitlines()
                             if re.match(r"^\s*\d+\s*[.)]", l)]
                    if (len(steps) >= 2
                            and not ptext.startswith("Model hatası")):
                        messages.append({"role": "user", "content":
                            "[SİSTEM-PLAN] İstek için önceden "
                            "çıkarılmış plan — adımları sırayla uygula; "
                            "her adımın sonucunu araç çıktısıyla "
                            "DOĞRULA, doğrulamadan 'yaptım' deme:\n"
                            + "\n".join(steps)})
                        if _agent_event:
                            _agent_event({"type": "plan",
                                          "steps": steps})
                        journal.append(
                            "system", f"Plan-first: {len(steps)} adım",
                            data={"preview": ptext[:300]})
                except Exception:
                    pass   # plan üretilemezse normal akış
            with llm.hold():   # ajan döngüsü boyunca idle-unload kapalı
                ag = run_agent(messages, _llm_call, _dispatch_text,
                               max_rounds=_rounds, on_event=_agent_event,
                               final_tools={"ask_user"},
                               tool_schemas=openai_tools(),
                               should_stop=_should_stop)
            ag["load_ms"] = load_ms
            return ag

        t_agent0 = time.perf_counter()
        agent = _overflow_retry(
            _run_gguf(active), lambda: _run_gguf(active))
        t_load_ms = agent.get("load_ms", 0)
        # Faz 4 — öğrenen routing: transport sağlığı _llm_call'da
        # zaten yazılıyor; burada GÖREV sonucu da sağlık kaydına
        # girer — hangi model hangi işte tamamlayabildiği routing
        # skoruna yansır.
        try:
            from marjio.core.routing import routing as _rt_task
            _task_ok = bool(agent.get("final")) and not str(
                agent.get("reply", "")).startswith("Model hatası")
            _rt_task.set_health(
                getattr(active, "id", None) or active.name,
                _task_ok,
                int((time.perf_counter() - t_agent0) * 1000))
        except Exception:
            pass
        escalated = None

        # Otomatik eskalasyon: hızlı model tur limitini doldurduysa,
        # hata verdiyse veya boş kaldıysa derin profile bir kez düş.
        if (settings.get("models", "auto_escalate", True)
                and not agent.get("load_failed")
                and (not agent.get("final", True)
                     or str(agent.get("reply", "")).startswith(
                         "Model hatası")
                     or len(str(agent.get("reply", "")).strip()) < 3)):
            esc_to = _escalation_target(active)
            if esc_to is not None:
                journal.append(
                    "model",
                    f"Oto-eskalasyon: {active.name} → {esc_to.name}",
                    data={"reason": "hizli model basarisiz"})
                agent2 = _overflow_retry(
                    _run_gguf(esc_to), lambda: _run_gguf(esc_to))
                t_load_ms += agent2.get("load_ms", 0)
                ok2 = (agent2.get("final", True)
                       and not str(agent2.get("reply", "")).startswith(
                           "Model hatası")
                       and len(str(agent2.get("reply", "")).strip()) >= 3)
                if ok2 or not agent.get("final", True):
                    agent, active, escalated = agent2, esc_to, esc_to.name
                    agent["reply"] = (f"_⤴ {esc_to.name} ile yeniden "
                                      f"denendi._\n\n"
                                      + agent["reply"])
        # Faz 3 — reflection: çok araçlı başarılı iş bitince tek
        # seferlik öz-değerlendirme (ayar: chat.reflection). llm.chat
        # kullanılır — _llm_call stream yolunda metni kullanıcıya
        # sızdırırdı. Sonuç journal'a + agent meta'sına düşer.
        if (settings.get("chat", "reflection", False)
                and int(agent.get("tool_calls") or 0) >= 2
                and agent.get("final", True)
                and not str(agent.get("reply", "")).startswith(
                    "Model hatası")):
            try:
                rr = llm.chat([
                    {"role": "system", "content":
                     "Sen bir yansıtma (reflection) modülüsün. Az önce "
                     "tamamlanan işi 2-3 cümlede değerlendir: ne yapıldı, "
                     "doğrulandı mı, ne öğrenildi ya da eksik kaldı? "
                     "Sadece değerlendirme yaz, yeni iş yapma."},
                    {"role": "user", "content":
                     f"İstek: {body.message[:400]}\n"
                     f"Kullanılan araçlar: "
                     f"{', '.join(agent.get('tools') or [])}\n"
                     f"Sonuç özeti: "
                     f"{(agent.get('reply') or '')[:800]}"}])
                refl = (rr.get("reply") or "").strip() if rr.get("ok") \
                    else ""
                if refl and not refl.startswith("Model hatası"):
                    agent["reflection"] = refl[:600]
                    journal.append(
                        "system", "Ajan yansıması",
                        data={"reflection": refl[:300],
                              "tools": agent.get("tools")})
            except Exception:
                pass
        reply, used = agent["reply"], f"llama.cpp:{active.name}"
        if agent.get("tool_calls"):
            used += f"+{agent['tool_calls']}arac"
        if escalated:
            used += f" ⤴esk:{escalated}"
        # ikinci göz için akışsız çağrı (stream'u tekrar tetikleme)
        _review_call = lambda msgs: (
            lambda r: r["reply"] if r.get("ok")
            else f"Model hatası: {r.get('error')}")(llm.chat(msgs))
    # 3) Etkin ollama modeli (eski backend — geriye dönük uyumluluk)
    elif active is not None and active.backend == "ollama":
        if not ost["reachable"]:
            started = ollama.ensure_running()
            if not started.get("ok"):
                _ar_finish(False)
                return {"reply": f"Ollama başlatılamadı: {started.get('error')}",
                        "llm": False, "mode": engine.mode.value}
        model_name = body.model or _ollama_model_name(active)
        _llm_label["name"] = model_name

        def _ollama_call(msgs):
            r = ollama.chat(model_name, msgs)
            if "error" in r:
                return {"error": str(r["error"]),
                        "text": f"Model hatası: {r['error']}"}
            return {"text": r.get("message", {}).get(
                "content", "(boş yanıt)")}

        agent = _overflow_retry(
            run_agent(messages, _ollama_call, _dispatch_text,
                      max_rounds=_rounds, on_event=_agent_event,
                      final_tools={"ask_user"}, should_stop=_should_stop),
            lambda: run_agent(messages, _ollama_call, _dispatch_text,
                              max_rounds=_rounds, on_event=_agent_event,
                              final_tools={"ask_user"}, should_stop=_should_stop))
        reply, used = agent["reply"], f"ollama:{model_name}"
        if agent.get("tool_calls"):
            used += f"+{agent['tool_calls']}arac"
        _review_call = lambda msgs: ollama.chat(
            model_name, msgs).get("message", {}).get("content", "")
    # 4) Zaten çalışan harici llama-server varsa onu kullan
    elif st["reachable"]:
        _native_on2 = [bool(settings.get("models", "native_tools", True))]

        def _llm_call(msgs, tools=None):
            r = llm.chat(msgs,
                         tools=tools if _native_on2[0] else None)
            if r["ok"]:
                return {"text": r["reply"],
                        "finish_reason": r.get("finish_reason"),
                        "tool_calls": r.get("tool_calls") or []}
            err = str(r.get("error") or "bilinmeyen hata")
            if tools and _native_on2[0] and _native_unsupported(err):
                _native_on2[0] = False
                journal.append(
                    "model",
                    "Native tools desteklenmiyor — metin "
                    "protokolüne düşüldü")
                return _llm_call(msgs)
            return {"error": err,
                    "text": f"Model hatası: {err}"}
        with llm.hold():   # ajan döngüsü boyunca idle-unload kapalı
            agent = _overflow_retry(
                run_agent(messages, _llm_call, _dispatch_text,
                          max_rounds=_rounds, on_event=_agent_event,
                          final_tools={"ask_user"},
                          tool_schemas=openai_tools(),
                          should_stop=_should_stop),
                lambda: run_agent(messages, _llm_call, _dispatch_text,
                                  max_rounds=_rounds, on_event=_agent_event,
                                  final_tools={"ask_user"},
                                  tool_schemas=openai_tools(),
                                  should_stop=_should_stop))
        reply, used = agent["reply"], "llama.cpp"
        if agent.get("tool_calls"):
            used += f"+{agent['tool_calls']}arac"
        _review_call = lambda msgs: (
            lambda r: r["reply"] if r.get("ok")
            else f"Model hatası: {r.get('error')}")(llm.chat(msgs))
    else:
        reply = _rule_reply(body.message, project_ctx)
        used = "kural"
        _review_call = None

    # İkinci göz (review_pass): model yanıtını bir kez eleştirip
    # gerekirse düzeltilmiş halini üretir — swarm-lite, aynı model.
    # PLAN-3.0 Faz 2.2: ayar kapalıyken bile sağlık sinyalleri
    # kötüyse (parse hatası / çoğu araç çıktısı hata / boş yanıt)
    # otomatik bir inceleme turu çalışır — tek seferlik.
    _auto_review = False
    try:
        _ag_r = agent if "agent" in locals() and agent else {}
        _bo, _to = errordetect._tool_error_rate(
            _ag_r.get("tool_outputs"))
        _auto_review = bool(
            _ag_r.get("unparsed_tool_blocks")
            or (_to >= 2 and _bo / _to >= 0.5)
            or not str(reply or "").strip())
    except Exception:
        _auto_review = False
    try:
        if (_review_call is not None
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
                     "Yukarıdaki yanıtı eleştir: hata, eksik veya "
                     "belirsizlik varsa düzeltilmiş TAM halini ver; "
                     "sorun yoksa yalnızca 'OK' yaz."}]
                rev = str(_review_call(rev_msgs)).strip()
            finally:
                _activity_done("llm")
            if rev and not rev.upper().startswith("OK"):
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
    thinking = _llm_meta.get("reasoning", "")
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
        _ag_unp = agent if "agent" in locals() and agent else {}
        _unp = _ag_unp.get("unparsed_tool")
        _unp_n = int(_ag_unp.get("unparsed_tool_blocks") or 0)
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
        _vtools = (agent.get("tools") if "agent" in locals() else None) \
            or used_tools
        _vouts = (agent.get("tool_outputs")
                  if "agent" in locals() else None)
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
                                recent_effect=_recent_effect)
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
                _icard = {
                    "title": "💡 Tekrarlanan istek — komut önerisi",
                    "rows": [{"k": "Öneri", "v": _itxt}],
                    "actions": [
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
                    ],
                }
                reply += ("\n\n```uicard\n" +
                          _json.dumps(_icard, ensure_ascii=False) + "\n```")
    except Exception:
        pass
    # P2 — ilk öğrenilen adda görünür onay sorusu
    try:
        import re as _re
        _name_m = _re.search(
            r"(?:benim adım|adım|ben\s+)\s+([A-ZÇĞİÖŞÜ][a-zçğıöşü]{1,20})\b",
            body.message or "")
        if _name_m and not (_re.search(r"doğru mu|değil mi", reply or "", re.I)):
            reply += (f"\n\n😊 Adını **{_name_m.group(1)}** olarak kaydettim, "
                      "doğru mu?")
    except Exception:
        pass

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    ctx_used = _est_tokens(messages)
    ctx_limit = _eff_ctx_limit(active)
    eff_mode = req_mode.value if req_mode else engine.mode.value
    # Checkpoint: ajan araç turu limitine çarptıysa/erken kapandıysa
    # görevi işaretle — "devam et" ile resume edilir.
    _ckpt = bool("agent" in locals() and agent
                 and (agent.get("limit_reached")
                      or agent.get("final") is False))
    _ar_finish()
    _agent = agent if "agent" in locals() else {}
    # O1/O2 — gerçek araç adımları (süre + çıktı), ajan kaydından gelir.
    _durations = _agent.get("tool_durations") or []
    _steps = [{"label": str(o.get("tool") or "araç"),
               "status": "done",
               "duration_ms": int(_durations[i]) if i < len(_durations) else 0,
               "detail": str(o.get("text") or "")[:300]}
              for i, o in enumerate(_agent.get("tool_outputs") or [])
              if isinstance(o, dict)]
    _timeline = {"steps": _steps,
                 "elapsed_ms": sum(s["duration_ms"] for s in _steps)}
    _tools = _agent.get("tools") or None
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
        tool_outputs=_agent.get("tool_outputs"),
        unparsed_tool_blocks=_unp_n,
        verify_warnings=_vwarns,
        model_retries=int(_agent.get("retries") or 0),
        overflow_retry=bool(_agent.get("context_overflow")))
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
                           data={"xp": _cw.get("xp")})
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
        "memories": len(_mem_used or []),
        "sources": len(collected_sources or []),
        "tools": list(_tools or []),
        "steps": len(_steps or []),
        "unparsed_tool_blocks": _unp_n or 0,
        "health_level": _health.get("level"),
        "health_score": _health.get("score"),
    }
    return {"reply": reply, "llm": llm.status()["reachable"]
            or used.startswith(("llama.cpp", "ollama")),
            "mode": eff_mode, "backend": used,
            "model": active.name if active else None,
            "routed_from": routed_from,
            "elapsed_ms": elapsed_ms,
            "ctx_used": ctx_used, "ctx_limit": ctx_limit,
            "sources": collected_sources[:12],
            "memories": _mem_used[:4],
            "artifacts": agent_artifacts[:8],
            "thinking": thinking[:4000] if thinking else "",
            "load_ms": t_load_ms,
            "tools": _tools,
            "run_id": _ar.get("id"),
            "steps": _steps, "timeline": _timeline, "report": _report,
            "unparsed_tool_blocks": _unp_n,
            "unparsed_tool_hint": _unp_hint,
            # PLAN-3.0 Faz 1 — Error Radar: tur sağlık skoru
            "health": _health,
            "trace": _trace,
            "stopped": bool(_agent.get("stopped")),
            "checkpoint": _ckpt,
            "checkpoint_task": body.message[:160] if _ckpt else None,
            "needs_input": bool(_agent.get("needs_input")),
            "character": ({"level": _char_level,
                           "leveled": _char_leveled}
                          if _char_level else None)}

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
            _vm2.index_async(
                "chat",
                f"Kullanıcı: {body.message[:400]}\n"
                f"Marjio: {reply[:800]}",
                project_id=body.project_id or "", ref=_ref)
        except Exception:  # noqa: BLE001 — indeksleme opsiyonel
            pass
        if body.project_id:
            memory.remember(
                body.project_id, "note",
                f"Kullanıcı: {body.message}\n"
                f"Marjio: {(res.get('reply') or '')[:500]}",
                source="chat")
    except Exception:
        pass
    return res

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
            res = _srv._chat_impl(body, on_delta=lambda c: emit({"delta": c}),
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
        while True:
            payload = q.get()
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

