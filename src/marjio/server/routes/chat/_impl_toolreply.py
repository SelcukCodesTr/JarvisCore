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
    _swarm_pending_peek, _swarm_pending_take, _swarm_revise,
)
from ._impl_slash import (  # noqa: E402
    _HELP_TEXT, _SLASH_EXIT, _h_slash_flow, _h_slash_fs_media,
    _h_slash_info, _run_plan,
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




# Kanonik slash-komut listesi — /api/capabilities ve UI buradan beslenir.
# _tool_reply'deki handler'larla senkron tut.
SLASH_COMMANDS = [
    "/yardim", "/help", "/onay", "/onay-tum", "/onay-tumu",
    "/onayla", "/reddet", "/approve", "/approve-all", "/deny",
    "/model", "/modeller", "/derin",
    "/ozet", "/rapor", "/hafta", "/plan",
    "/hatirlat", "/hatirla", "/ruh", "/checkpoint", "/wt", "/dod",
    "/iyilestir", "/test",
    "/oku", "/yaz", "/ls", "/calistir", "/ara",
    "/konus", "/dinle", "/video", "/resim", "/yazim",
    "/site", "/web", "/link", "/pano",
    "/arastir", "/arastirma", "/araştır", "/araştırma", "/research",
    "/bol", "/parcala", "/parçala", "/swarm", "/ajan",
    "/plan-duzelt", "/plan-düzelt", "/planduzelt",
    "/isler", "/jobs", "/gorevler", "/mcp", "/mcp-durum",
    "/surum", "/version", "/v", "/guven", "/neden", "/why",
    "/karakter", "/otonom",
]

# UI slash menüsü açıklamaları — alias → kısa Türkçe açıklama.
# SLASH_COMMANDS ile senkron tut; menüde komut adı yanında görünür.
SLASH_COMMAND_INFO = {
    "/yardim": "Komut listesi ve yardım", "/help": "Komut listesi ve yardım",
    "/onay": "Bekleyen işlemi onayla", "/onayla": "Bekleyen işlemi onayla",
    "/approve": "Bekleyen işlemi onayla",
    "/onay-tum": "Tüm bekleyenleri onayla", "/onay-tumu": "Tüm bekleyenleri onayla",
    "/approve-all": "Tüm bekleyenleri onayla",
    "/reddet": "Bekleyeni reddet", "/deny": "Bekleyeni reddet",
    "/model": "Model değiştir", "/modeller": "Kurulu modeller",
    "/derin": "Detaylı model listesi",
    "/ozet": "Kısa özet", "/rapor": "Durum raporu",
    "/hafta": "Haftalık içgörü", "/plan": "Görev planı çıkar",
    "/hatirlat": "Hatırlatıcı kur", "/hatirla": "Hatırlatıcı kur",
    "/ruh": "Karakter tonu seç", "/checkpoint": "Checkpoint kaydet",
    "/wt": "Git worktree izolasyonu", "/dod": "Tanım-koruma onarımı",
    "/iyilestir": "Kendini iyileştir (Efsane+)", "/test": "Test çalıştır",
    "/oku": "Dosya oku", "/yaz": "Dosya yaz", "/ls": "Klasör listele",
    "/calistir": "Komut çalıştır", "/ara": "Dosyalarda ara",
    "/konus": "Sesli konuş", "/dinle": "Dinle (STT)",
    "/video": "Video üret", "/resim": "Görsel üret", "/yazim": "Yazım öner",
    "/site": "Site aç", "/web": "Web'de aç", "/link": "Bağlantı önizle",
    "/pano": "Panoyu oku",
    "/arastir": "Web araştırması", "/arastirma": "Web araştırması",
    "/araştır": "Web araştırması", "/araştırma": "Web araştırması",
    "/research": "Web araştırması",
    "/bol": "Görevi parçalara böl (swarm)", "/parcala": "Görevi parçalara böl",
    "/parçala": "Görevi parçalara böl", "/swarm": "Swarm çalıştır",
    "/ajan": "Ajan görevi",
    "/plan-duzelt": "Planı düzelt", "/plan-düzelt": "Planı düzelt",
    "/planduzelt": "Planı düzelt",
    "/isler": "Arka plan işleri", "/jobs": "Arka plan işleri",
    "/gorevler": "Arka plan işleri",
    "/mcp": "MCP sunucuları", "/mcp-durum": "MCP durumu",
    "/surum": "Sürüm bilgisi", "/version": "Sürüm bilgisi",
    "/v": "Sürüm bilgisi",
    "/guven": "Oturum güveni aç/kapat", "/neden": "Karar izi (trace)",
    "/why": "Karar izi (trace)",
    "/karakter": "Karakter kartı",
    "/otonom": "Otonom ajan görevi (arka plan)",
}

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

    # Doğal dil onay/red — onay bekleyen işlem varken 'onayla/evet/
    # olur' ve 'iptal/vazgeç/hayır' da onay akışına girer. Saha
    # vakası: kullanıcı 'onayla' yazınca düz mesaj sayıldı, model
    # aracı tekrar çağırıp İKİNCİ pending onay oluşturdu.
    try:
        _has_pend = bool(_pending_tools) or _swarm_pending_peek()
    except Exception:
        _has_pend = False
    if _has_pend:
        # Red ÖNCE — 'onaylama/vazgeçme' kalıbı 'onayla' önekiyle
        # çakışır; ret kontrolü approve'dan önce gelmeli.
        if re.search(
                r"(?<!\w)(?:iptal\w*|vazgeç\w*|vazgec\w*|hayır|hayir|"
                r"reddet\w*|onaylama\w*|yapma\w*|dur\b|iptal\s+et\w*)",
                low):
            if _swarm_pending_drop():
                return {"reply": "🧩 Plan iptal edildi — alt görevler "
                                 "çalıştırılmadı.", "backend": "arac"}
            return {"reply": _reject_pending(), "backend": "arac"}
        # Cümle-içi onay — saha vakası: 'WebPage'i sil. onaylıyorum'
        # gibi birleşik mesajlarda onay ifadesi sonda/ara gelir;
        # birebir eşleşme yetmez. Onay kalıbı herhangi bir yerde
        # geçiyorsa bekleyen işlem onaylanır (kalan metin yeni talep
        # olarak zaten pending'in konusu olur).
        if re.search(
                r"(?<!\w)(?:onayla(?!ma\b)\w*|onaylıyorum|onay\s*ver\w*|"
                r"onay\s+veriyorum|evet|olur|kabul\w*|tamam\s+onay\w*|"
                r"lütfen\s+onayla\w*|evet\s+onayla\w*)",
                low):
            pend = _swarm_pending_take()
            if pend is not None:
                return _swarm_execute(pend["task"], pend["subs"],
                                      pend["conv_id"], pend["project_id"])
            return {"reply": _approve_pending(), "backend": "arac"}

    parts = msg.strip().split(None, 1)
    cmd = parts[0].lower() if parts else ""
    arg = parts[1] if len(parts) > 1 else ""

    for _h in (_h_slash_info, _h_slash_fs_media, _h_slash_flow):
        _r = _h(cmd, arg, project_id)
        if _r is _SLASH_EXIT:
            return None
        if _r is not None:
            return _r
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
