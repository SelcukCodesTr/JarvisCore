"""Araç/MCP/biçimlendirme katmanı — _impl.py'den çıkarıldı (v2.2.4).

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

for _n in ('Action', 'ActionType', 'ChatIn', 'MAX_TOOL_ROUNDS', 'ToolCallIn', '_PENDING_LOCK', '_TOOL_MAP', '_active_model', '_activity', '_activity_done', '_approve_pending', '_brief_reply', '_checkpoint_reply', '_clipboard', '_create_project', '_extract_video_frames', '_get_active_id', '_gpu_busy_reply', '_list_models_reply', '_load_args', '_load_session_history', '_mcp', '_mode_enum', '_model_fit_warning', '_model_status_reply', '_ollama_model_name', '_pending_save', '_pending_tools', '_proactive_context', '_reject_pending', '_report_reply', '_research_query', '_stt_lang', '_switch_model', '_temporal_recall', '_tools_mod', '_tts_voice', '_video_intent_path', '_vision_args', '_watchfolders', 'agentruns', 'app', 'compress_agent_messages', 'conversations', 'customtools', 'devam_note', 'engine', 'journal', 'llm', 'media', 'memory', 'model_messages', 'models', 'norm_special', 'normalize_path', 'ollama', 'persona', 'planner', 'reminders', 'rule_intent', 'run_agent', 'settings', 'skillpacks', 'special_label', 'special_names', 'tools', 'verify_claims', 'workspaces'):
    try:
        globals()[_n] = getattr(_srv, _n)
    except AttributeError:
        pass


from ._impl_helpers import _format_tool_result_raw, _mcp_text


def _mcp_invoke(name: str, arguments: dict | None,
                approved: bool) -> "ToolResult":
    """mcp:<sunucu>:<araç> çağrısını politika kapısından geçirip çalıştırır."""
    from marjio.core.tools import ToolResult
    parts = name.split(":", 2)
    if len(parts) != 3:
        return ToolResult(False, name, {},
                          {"error": f"Geçersiz MCP adı: {name}"})
    _pre, sid, tname = parts
    action = Action(type=ActionType.RUN_COMMAND, command=name,
                    approved=approved)
    d, early = tools._gate(action)
    if early:
        return early
    res = _mcp.call(sid, tname, arguments or {})
    ok = bool(res.get("ok"))
    journal.append("tool", f"MCP çağrısı: {name}",
                   data={"server": sid, "tool": tname, "ok": ok})
    return ToolResult(ok, name, d.to_dict(), {
        "server": sid, "tool": tname,
        "text": _mcp_text(res) if ok else res.get("error", "?"),
        "raw": res})


def _mcp_missing(name: str) -> "ToolResult":
    from marjio.core.tools import ToolResult
    return ToolResult(False, name, {}, {
        "error": f"MCP aracı bulunamadı: {name} — sunucu kapalı veya "
                 "araç listesi eski; Ayarlar'dan MCP'yi yenileyin."})


def _register_mcp_tools(*, refresh: bool = False) -> int:
    """Keşfedilen MCP araçlarını _TOOL_MAP'e kaydeder (onay akışı için)."""
    try:
        tools_found = _mcp.all_tools(refresh=refresh)
    except Exception:
        return 0
    n = 0
    for t in tools_found:
        name = f"mcp:{t['server']}:{t['name']}"
        if name not in _TOOL_MAP:
            _TOOL_MAP[name] = (
                lambda t_, b, n_=name: _mcp_invoke(
                    n_, b.arguments or {}, b.approved))
            n += 1
    return n


def _write_guard(path: str, project_id: str | None,
                 user_text: str) -> str | None:
    """R3 — mutlak yazma yolu kullanıcı tarafından verilmediyse ve
    bilinen yazılabilir köklerin altındaysa uyarı metni döner.

    Modelin sürücü/kök uydurmasını (örn. `E:\\dosya.md`) mekanik
    olarak yakalar: kullanıcı mesajında path geçmiyorsa ve hedef
    {ev dizini, repo kökü, proje kökü, cwd} altında değilse araç
    çalışmaz; uyarı modelin tool çıktısı olarak geri döner ve model
    kendini düzeltebilir.
    """
    try:
        p = Path(str(path)).expanduser().resolve()
    except Exception:
        return None
    if not p.is_absolute():
        return None
    ut = (user_text or "")
    if str(p) in ut or str(p).lower() in ut.lower():
        return None
    roots = [Path.home(), _srv.ROOT, Path.cwd()]
    proj = workspaces.get(project_id) if project_id else None
    if proj and proj.get("root_path"):
        roots.append(Path(proj["root_path"]))
    for r in roots:
        try:
            r.resolve()
            p.relative_to(r.resolve())
            return None
        except (ValueError, OSError):
            continue
    return (f"PATH GUARD: `{p}` kullanıcının verdiği bir yol değil ve "
            f"bilinen yazılabilir köklerin (ev dizini, proje kökü, "
            f"uygulama dizini) dışında. Bu yola YAZMA/DÜZENLEME/SİLME. "
            f"Kullanıcının mesajındaki tam yolu kullan; göreli isim "
            f"verirsen proje köküne bağlanır. Emin değilsen ask_user "
            f"ile sor.")


def _format_tool_result(result) -> str:
    """Araç sonucunu metne çevirir + secret kalıplarını maskeler."""
    from marjio.core.redact import mask
    return mask(_format_tool_result_raw(result))


def _route_model(message: str, has_image: bool = False):
    """Mesaj niyetine göre en uygun GGUF modeli seçer (auto_route).

    Kod ağırlıklı istek → coder/kod profili; araştırma/analiz → derin
    profil veya büyük model; diğer → None (seçili model kalsın).
    Routing tablosunda (data/routing.json) kategori için açık model
    atanmışsa sezgisel skoru ezer.
    """
    low = message.lower()
    cands = [m for m in models.all(enabled_only=True)
             if m.backend == "gguf"]
    if not cands:
        return None

    # Kategori belirle — önce kural tablosuna bak
    # Türkçe ekler \b sınırını deler ("hatasını", "dosyasını") — iş
    # sinyali kökleri sınırsız kuyrukla eşleşir; saf sohbet fiilleri
    # ("anlat", "öner") bu listeye girmez.
    code_hit = bool(re.search(
        r"\b(?:kod\w*|code\w*|python\w*|javascript\w*|typescript\w*|"
        r"hata\w*|debug\w*|bug\w*|sql\w*|regex\w*|fonksiyon\w*|"
        r"class\w*|api\b|script\w*|program\w*|yazilim\w*|yazılım\w*|"
        r"refactor\w*|mimari\w*|architecture\w*|optimize\w*|"
        r"performans\w*|düzelt\w*|duzelt\w*|dosya\w*|klasor\w*|"
        r"klasör\w*|proje\w*|görev\w*|gorev\w*|oluştur\w*|olustur\w*|"
        r"geliştir\w*|gelistir\w*|değiştir\w*|degistir\w*|"
        r"güncelle\w*|guncelle\w*|ekle\w*|yükle\w*|yukle\w*|"
        r"test\w*|bağla\w*|bagla\w*|taşı\w*|tasi\w*)", low))
    deep_hit = bool(re.search(
        r"(ara[sş]t[ıi]r|analiz|karsilastir|karşılaştır|derin|rapor|"
        r"neden|detayl[ıi]|karsilastirma|özetle|incele|karma[sş][ıi]k|"
        r"çok\s+zor|mümkünse\s+en\s+iyi|kapsamlı|strateji|mimari)", low))

    if has_image:
        category = "vision"
    elif code_hit:
        category = "code"
    elif deep_hit:
        category = "deep"
    else:
        category = "light"

    try:
        from marjio.core.routing import routing
        pinned = routing.get().get(category) or \
            routing.get().get("default")
        if pinned:
            hit = next((m for m in cands if m.id == pinned), None)
            if hit is not None:
                return hit
    except Exception:
        pass

    if has_image:
        blob_m = lambda m: (f"{m.id} {m.name} "
                            f"{' '.join(m.tasks or [])}").lower()
        vis = [m for m in cands
               if re.search(r"vl|vision|görsel|gorunt", blob_m(m))]
        return (max(vis, key=lambda m: m.size_bytes or 0)
                if vis else None)

    def score(m) -> int:
        blob = f"{m.id} {m.name} {m.profile} {' '.join(m.tasks or [])}".lower()
        s = 0
        if code_hit and re.search(r"coder|code|kod", blob):
            s += 4
        if deep_hit and (m.profile == "derin"
                         or re.search(r"122b|30b|14b|glm|ornith|air", blob)):
            s += 4
        # Derin işte profil tercihi tie-break: 'derin' işaretli model
        # aynı skorda öne geçsin (isim/ebat çakışmalarında)
        if deep_hit and m.profile == "derin":
            s += 1
        # Genel bonus: derin işler büyük model sever
        if deep_hit and m.size_bytes > 10 * 1024**3:
            s += 1
        return s

    if code_hit or deep_hit:
        best = max(cands, key=score)
        return best if score(best) > 0 else None

    # Sinyal yoksa: günlük sohbeti yavaş 'derin' modele yollama —
    # en uygun hafif modeli seç (hızlı > dengeli > derin sırası).
    _prof_order = {"hizli": 0, "dengeli": 1, "derin": 3, "izole": 4}
    light = [m for m in cands if m.profile != "derin"] or cands
    return min(light, key=lambda m: (_prof_order.get(m.profile, 2),
                                     -(m.size_bytes or 0)))


def _escalation_candidates(active):
    """Başarısız hızlı model için derin profil yedekleri — büyükten küçüğe.

    'derin' profilliler önce; profil yoksa tüm GGUF'lar boyuta göre.
    """
    cands = [m for m in models.all(enabled_only=True)
             if m.backend == "gguf" and m.id != active.id
             and m.profile == "derin"]
    if not cands:
        # derin profil yoksa en azından farklı/büyük bir model dene
        cands = [m for m in models.all(enabled_only=True)
                 if m.backend == "gguf" and m.id != active.id]
    return sorted(cands, key=lambda m: (m.profile == "derin",
                                        m.size_bytes or 0),
                  reverse=True)


def _escalation_target(active):
    """Preflight'tan geçen ilk eskalasyon adayı; yoksa None."""
    for cand in _escalation_candidates(active):
        try:
            _la = _load_args(cand.path,
                             ctx_override=getattr(cand, "ctx_size", 0)
                             or None)
            pre = llm._preflight(cand.path, _la["ctx_size"],
                                 _la["n_gpu_layers"])
        except Exception:
            continue
        if pre.get("ok"):
            return cand
        journal.append(
            "model",
            f"Eskalosyon adayı belleğe sığmadı: {cand.name}",
            data={"need_mb": pre.get("need_mb"),
                  "avail_mb": ((pre.get("ram_free_mb") or 0)
                               + (pre.get("vram_free_mb") or 0))})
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
