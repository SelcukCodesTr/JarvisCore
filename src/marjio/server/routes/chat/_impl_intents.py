"""Niyet/intent işleyicileri — _impl.py'den çıkarıldı (v2.2.4).

app.py global'lerine `_impl.py` ile aynı desenle import anında bağlanır
(store'lar obje referansı — metod çağrıları güncel kalır). İç fonksiyon
bağımlılıkları modül içi import'larla çözülür; `_chat_impl`/`_tool_reply`
gibi merkezî fonksiyonlar `_impl.py`'de kalır — döngü yok.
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
from ._impl_tools import (
    _format_tool_result, _mcp_missing, _register_mcp_tools,
    _write_guard,
)


from ._impl_intents_cmds import (  # noqa: F401
    _SOCIAL_ALIASES, _SOCIAL_PLATFORMS, _WEEKDAY_ABBR, _WEEKDAY_TR,
    _content_post_intent, _hatirlat_command, _karakter_command,
    _ruh_command, _schedule_reminder_intent, _social_post_intent,
    _system_install_intent,
)
from ._impl_intents_builtin import (  # noqa: F401
    _h_det_status, _h_info_intents, _h_media_intents,
)

def _dispatch_intent(intent: dict, project_id: str | None = None,
                     user_text: str = "", on_preview=None):
    """Orkestratör/kural niyetini çalıştırılabilir sonuca çevirir."""
    global _pending_tools
    tool = intent.get("tool")

    # Ürün profili gating — aracın minimum paketi karşılanmıyorsa
    # çalıştırma; kullanıcıya dürüst "pakette yok" mesajı döner.
    try:
        from marjio.core import profile as _prof  # noqa: PLC0415
        if tool and not _prof.tool_allowed(str(tool)):
            return {"reply": (f"🔒 `{tool}` aracı mevcut "
                    f"**{_prof.current()}** profiline dahil değil — "
                    "bu özellik üst pakette."),
                    "backend": "orchestrator"}
    except Exception:
        pass

    # Netleştirme pseudo-aracı: run_agent final_tools ile turu erken
    # kapatır; çıktı kullanıcıya soru olarak döner. Sonraki kullanıcı
    # mesajı normal bir sohbet turu olarak devam eder.
    if tool == "ask_user":
        q = str(intent.get("question") or intent.get("query")
                or intent.get("text") or "").strip()
        if not q:
            q = "Devam etmeden önce bir şeyi netleştirmem gerekiyor — " \
                "ne yapmamı istiyorsun?"
        return {"reply": q, "backend": "orchestrator",
                "needs_input": True}

    if tool == "schedule_reminder":
        return _schedule_reminder_intent(intent)

    if tool == "system_install":
        return _system_install_intent(intent)

    if tool == "social_post":
        return _social_post_intent(intent)

    if tool == "content_post":
        return _content_post_intent(intent)

    # "buraya/buna/klasöre" gibi belirsiz veya göreli yollar → seçili
    # proje köküne bağla ("bu klasöre not.txt yaz" → kök\not.txt)
    if project_id and tool in ("list_dir", "read_file", "write_file",
                               "edit_file", "multi_edit", "grep_code",
                               "search_files", "create_dir", "delete_path"):
        p = workspaces.get(project_id)
        if p:
            path = normalize_path(intent.get("path") or "")
            if not path:
                intent = {**intent, "path": p["root_path"]}
            elif not re.match(r"^([A-Za-z]:[\\/]|\\\\)", path):
                intent = {**intent,
                          "path": str(Path(p["root_path"]) / path)}

    # R3: mutlak yazma yolu kullanıcı tarafından verilmediyse ve
    # bilinen köklerin altındaysa çalıştırma — uyarı tool çıktısı olur.
    if tool in ("write_file", "edit_file", "multi_edit", "create_dir",
                "delete_path"):
        _cands = [intent.get("path")] + list(intent.get("paths") or [])
        for _gp in _cands:
            if not _gp:
                continue
            _w = _write_guard(str(_gp), project_id, user_text)
            if _w:
                return {"reply": _w, "backend": "orchestrator"}

    if tool == "create_dir":
        targets = intent.get("paths") or (
            [intent["path"]] if intent.get("path") else [])
        if not targets:
            return {"reply": "Hangi klasör(ler) oluşturulsun? Örnek: "
                    "`C:\\projeler\\yeni-klasor` veya `assets ve src klasörleri`",
                    "backend": "orchestrator"}
        p = workspaces.get(project_id) if project_id else None
        lines = []
        for tp in targets:
            tp = normalize_path(str(tp))
            if p and not re.match(r"^([A-Za-z]:[\\/]|\\\\)", tp):
                tp = str(Path(p["root_path"]) / tp)
            body = ToolCallIn(tool="create_dir", path=tp,
                              approved=bool(intent.get("approved")))
            r = _TOOL_MAP["create_dir"](tools, body)
            lines.append(_format_tool_result(r))
        return {"reply": "\n".join(lines), "backend": "orchestrator"}

    if tool == "create_project":
        root = intent.get("root_path") or ""
        if not root:
            return {"reply": "Proje kök klasörü belirtilmedi. Örnek: "
                    "`C:\\projeler\\yeni-proje`", "backend": "orchestrator"}
        try:
            proj = _create_project(intent.get("name") or "Yeni Proje",
                                   root, intent.get("description", ""))
        except HTTPException as e:
            return {"reply": f"Proje oluşturulamadı: {e.detail}",
                    "backend": "orchestrator"}
        return {"reply": (f"✅ Proje oluşturuldu: **{proj['name']}**\n"
                          f"Kök: `{proj['root_path']}`\n"
                          f"İskelet: README, .gitignore, src/tests/docs\n"
                          f"{proj.get('starter_tasks', 0)} başlangıç görevi açıldı."
                          + ("" if proj["scaffold"]["git_init"]
                             else "\n⚠ git-init atlandı (git kurulu değil).")),
                "backend": "orchestrator", "project": proj["id"]}

    if tool == "add_task":
        if not project_id:
            return {"reply": "Görev eklemek için önce bir proje seçin "
                    "(sağdaki proje listesinden veya composer'daki seçiciden).",
                    "backend": "orchestrator"}
        if not workspaces.get(project_id):
            return {"reply": "Seçili proje bulunamadı.", "backend": "orchestrator"}
        t = workspaces.add_task(project_id, intent["title"])
        journal.append("system", f"Görev eklendi (orkestratör): {t['title']}",
                       data={"project_id": project_id, "task_id": t["id"]})
        return {"reply": f"✅ Görev eklendi: {t['title']}",
                "backend": "orchestrator"}

    _r = _h_info_intents(intent)
    if _r is not None:
        return _r

    _r = _h_media_intents(intent)
    if _r is not None:
        return _r

    # custom:<ad> — kullanıcı tanımlı komut şablonu → run_command'a
    # genişletilir; böylece onay/politika/kuyruk akışı aynen çalışır.
    if tool == "custom" or str(tool).startswith("custom:"):
        name = (str(tool).split(":", 1)[1] if ":" in str(tool)
                else str(intent.get("name") or intent.get("tool_name")
                         or ""))
        t = customtools.find(name)
        if not t:
            # kapalı kayıtları da kontrol et — mesajı netleştir
            t_off = customtools.find(name, enabled_only=False)
            if t_off:
                return {"reply": f"Özel araç '{t_off['name']}' devre dışı.",
                        "backend": "orchestrator"}
            return {"reply": f"Özel araç bulunamadı: {name or '?'}. "
                    "Kullanılabilirleri sormak için 'özel araçlar' de.",
                    "backend": "orchestrator"}
        args = str(intent.get("args") or intent.get("content")
                   or intent.get("query") or intent.get("pattern") or "")
        cmd = customtools.render(t["command"], args)
        journal.append("tool", f"Özel araç çağrıldı: {t['name']} → {cmd[:100]}",
                       data={"tool_id": t["id"], "args": args[:200]})
        intent = {**intent, "tool": "run_command", "command": cmd}
        tool = "run_command"

    # mcp:<sunucu>:<araç> — harici MCP sunucusu çağrısı
    if str(tool).startswith("mcp:"):
        _register_mcp_tools()
        args = intent.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {"input": args}
        body = ToolCallIn(
            tool=str(tool),
            arguments=args if isinstance(args, dict) else {},
            approved=bool(intent.get("approved")))
        if body.tool not in _TOOL_MAP:
            # Keşif eski olabilir — bir kez zorla tazele
            _register_mcp_tools(refresh=True)
        result = (_TOOL_MAP[body.tool](tools, body)
                  if body.tool in _TOOL_MAP
                  else _mcp_missing(body.tool))
        reply_txt = _format_tool_result(result)
        if result.data.get("pending_approval"):
            with _PENDING_LOCK:
                _pending_tools.append(
                    {"tool": body.tool, "arguments": body.arguments,
                     "_ts": time.time(),
                     "reason": str(result.data.get("reason") or
                                   "Dış dünya aracı — açık onay gerekli.")[:300],
                     "risk": str(result.data.get("risk") or
                                 result.data.get("risk_class") or "orta")[:60],
                     "rule": str(result.data.get("policy_rule") or "")[:120]})
                _pending_save()
            reply_txt += (f"\n_(bekleyen onay sayısı: {len(_pending_tools)} — "
                          "`/onay` onaylar)_")
        reply = {"reply": reply_txt, "backend": "mcp",
                 "tool": result.to_dict()}
        return reply

    # forge_tool: model {"tool":"forge_tool","name":..,"code":..}
    # veya {"arguments": {...}} üretebilir — tek biçime normalize et
    if tool == "forge_tool":
        fargs = intent.get("arguments")
        if isinstance(fargs, str):
            try:
                fargs = json.loads(fargs)
            except Exception:
                fargs = {}
        fargs = dict(fargs) if isinstance(fargs, dict) else {}
        for k in ("name", "code", "description", "desc"):
            if intent.get(k) is not None:
                fargs.setdefault(k, intent[k])
        fargs.setdefault("description",
                         fargs.pop("desc", "") or "")
        intent = {**intent, "arguments": fargs}

    # gmail: model flat alanlar (to/subject/body...) veya arguments
    # nesnesi üretebilir — forge_tool'daki gibi tek biçime indir.
    if tool == "gmail":
        gargs = intent.get("arguments")
        if isinstance(gargs, str):
            try:
                gargs = json.loads(gargs)
            except Exception:
                gargs = {}
        gargs = dict(gargs) if isinstance(gargs, dict) else {}
        for k in ("action", "op", "to", "subject", "body", "content",
                  "cc", "bcc", "message_id", "id", "query", "q",
                  "max_results", "label_ids"):
            if intent.get(k) is not None:
                gargs.setdefault(k, intent[k])
        intent = {**intent, "arguments": gargs}

    # browser_act: flat alanlar (action/selector/text/value/...) →
    # arguments nesnesi; url ToolCallIn alanı olarak kalır.
    if tool == "browser_act":
        bargs = intent.get("arguments")
        if isinstance(bargs, str):
            try:
                bargs = json.loads(bargs)
            except Exception:
                bargs = {}
        bargs = dict(bargs) if isinstance(bargs, dict) else {}
        for k in ("action", "op", "selector", "text", "value",
                  "direction", "amount", "session", "shot", "url"):
            if intent.get(k) is not None:
                bargs.setdefault(k, intent[k])
        intent = {**intent, "arguments": bargs}

    # artifact_*: flat alanlar → arguments nesnesi (toolmap _art_args
    # oradan okur); 'id' → 'artifact_id' takma adı da desteklenir.
    if str(tool).startswith("artifact_"):
        _akey = {"artifact_create": ("title", "kind", "content",
                                     "conversation_id", "project_id",
                                     "note"),
                 "artifact_update": ("artifact_id", "content", "title",
                                     "note"),
                 "artifact_list": ("conversation_id",),
                 "artifact_get": ("artifact_id",)}.get(str(tool), ())
        rargs = intent.get("arguments")
        if isinstance(rargs, str):
            try:
                rargs = json.loads(rargs)
            except Exception:
                rargs = {}
        rargs = dict(rargs) if isinstance(rargs, dict) else {}
        for k in _akey:
            if intent.get(k) is not None:
                rargs.setdefault(k, intent[k])
        if intent.get("id") is not None and "artifact_id" not in rargs:
            rargs.setdefault("artifact_id", intent["id"])
        intent = {**intent, "arguments": rargs}

    # --- deterministik durum/soru niyetleri (model'siz, gerçek veri) ----
    _r = _h_det_status(intent)
    if _r is not None:
        return _r

    if tool in _TOOL_MAP:
        kw = {k: v for k, v in intent.items() if k in
              ("path", "content", "command", "pattern", "cwd", "url",
               "approved", "old", "new", "replace_all", "sub", "extra",
               "query", "edits", "code", "file_glob", "patch",
               "arguments", "timeout", "source", "title", "project_id",
               "k", "semantic", "job_id", "refresh")}
        body = ToolCallIn(tool=tool, **kw)
        if on_preview is not None:
            try:
                from ._impl_preview import tool_preview  # noqa: PLC0415
                pv = tool_preview(tool, intent)
                if pv:
                    on_preview({"type": "preview", "tool": tool,
                                "preview": pv})
            except Exception:  # noqa: BLE001 — önizleme asla akışı bozmaz
                pass
        result = _TOOL_MAP[tool](tools, body)
        reply_txt = _format_tool_result(result)
        if result.data.get("pending_approval"):
            with _PENDING_LOCK:
                _pending_tools.append({k: v for k, v in kw.items()
                                       if v is not None})
                _pending_tools[-1]["_ts"] = time.time()
                _pending_tools[-1]["tool"] = tool
                _pending_tools[-1]["reason"] = str(
                    result.data.get("reason") or
                    "Politika kuralı gereği onay gerekiyor.")[:300]
                _pending_tools[-1]["risk"] = str(
                    result.data.get("risk") or
                    result.data.get("location_class") or "orta")[:60]
                _pending_tools[-1]["rule"] = str(
                    result.data.get("policy_rule") or "")[:120]
                _pending_save()
            reply_txt += (f"\n_(bekleyen onay sayısı: {len(_pending_tools)} — "
                          "`/onay` hepsini onaylar)_")
        reply = {"reply": reply_txt,
                 "backend": "orchestrator", "tool": result.to_dict()}
        srcs = _sources_from_result(result)
        if srcs:
            reply["sources"] = srcs
        # HTML çıktısı → canlı önizleme artifact'i
        if (result.ok and tool in ("write_file", "edit_file",
                                   "multi_edit") and
                str(result.data.get("path", "")).lower()
                .endswith((".html", ".htm"))):
            reply["artifacts"] = [{"type": "preview",
                                   "path": result.data["path"]}]
        # Doğrulama kancası: .py yazımı sonrası AST sözdizimi kontrolü
        if (result.ok and tool in ("write_file", "edit_file",
                                   "multi_edit", "apply_patch")
                and str(result.data.get("path", "")).lower()
                .endswith(".py")):
            verr = _verify_python(result.data.get("path", ""))
            if verr:
                reply_txt += (f"\n\n⚠ **Sözdizimi hatası:** {verr}\n"
                              "Dosya yazıldı ama Python parse edilemiyor — "
                              "düzeltmeyi öneririm.")
                reply["reply"] = reply_txt
        return reply

    return {"reply": f"Anlaşılan eylem desteklenmiyor: {tool}",
            "backend": "orchestrator"}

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
