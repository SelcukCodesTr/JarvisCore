"""FastAPI uygulaması — Marjio v0.1 çekirdek API'si.

Tüm dış etki üreten istekler PolicyEngine'den geçer; kararlar günlük'e
yazılır. Çalıştırma: `uvicorn marjio.server.app:app --port 8765`
"""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from marjio.core.conversations import ConversationStore          # noqa: E402
from marjio.core.journal import Journal                      # noqa: E402
from marjio.core.memory import MemoryStore                   # noqa: E402
from marjio.core.models import (                             # noqa: E402
    HardwareProbe, LlamaCppServer, ModelInventory, OllamaServer,
)
from marjio.core.media import MediaService                     # noqa: E402
from marjio.core.orchestrator import (                          # noqa: E402
    MAX_TOOL_ROUNDS, compress_agent_messages, devam_note,
    model_messages, normalize_path, parse_model_tool_call, rule_intent,
    run_agent, verify_claims,
)
from marjio.core.quarantine import quarantine                   # noqa: E402
from marjio.core.taskqueue import queue as task_queue           # noqa: E402
from marjio.core import agentruns                               # noqa: E402
from marjio.core.procedures import procedures                 # noqa: E402
from marjio.core.intent_graph import intent_graph           # noqa: E402
from marjio.core import counterpredict                      # noqa: E402
from marjio.core import errordetect                        # noqa: E402
from marjio.core import profile                            # noqa: E402
from marjio.core.archive import archive                         # noqa: E402
from marjio.core import customtools                             # noqa: E402
from marjio.core import skillpacks                              # noqa: E402
from marjio.core.mcp import mcp as _mcp                          # noqa: E402
from marjio.core import tooldiscovery                            # noqa: E402
from marjio.core.scaffold import scaffold_project, starter_tasks  # noqa: E402
from marjio.core.settings import SCHEMA, SettingsStore         # noqa: E402
from marjio.core.tools import ToolLayer                        # noqa: E402
from marjio.core import tools as _tools_mod                    # noqa: E402
from marjio.core.workspace import WorkspaceRegistry          # noqa: E402
from marjio.policy.engine import PolicyEngine                # noqa: E402
from marjio.policy.model import (                            # noqa: E402
    Action, ActionType, PermissionMode)

DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
SESSION_FILE = DATA / "chat_session.json"
ACTIVE_MODEL_FILE = DATA / "active_model.json"
# scheduler.py'deki günlük-bildirim mekanizması bunlara vekil ile bağlanır
# (testler app.* üzerinden monkeypatch'ler).
_DAILY_NOTIFY_FILE = DATA / "daily_notify.json"
_DAILY_NOTIFY_MEM: dict[str, str] = {}

def _load_session_history() -> list[dict[str, str]]:
    """Proje seçilmeden yürütülen sohbetin son turları (bağlam sürekliliği)."""
    try:
        return json.loads(SESSION_FILE.read_text(encoding="utf-8"))[-20:]
    except Exception:
        return []

def _save_session_history(history: list[dict[str, str]]) -> None:
    SESSION_FILE.write_text(
        json.dumps(history[-20:], ensure_ascii=False, indent=1),
        encoding="utf-8")

from marjio import __version__ as APP_VERSION

app = FastAPI(title="Marjio", version=APP_VERSION)

# --- Yerel güvenlik ---------------------------------------------------------
# DNS rebinding koruması: Host başlığı yalnızca localhost alias'larına
# izin verir; başka bir domain 127.0.0.1'e çözülse bile API'ye erişemez.
# İsteğe bağlı token: MARJIO_API_TOKEN env varsa /api/* için
# X-Marjio-Token header, ?token= veya marjio_token cookie'si gerekir.
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
_API_TOKEN = os.environ.get("MARJIO_API_TOKEN", "").strip()
_API_TOKEN_READ = os.environ.get("MARJIO_API_TOKEN_READ", "").strip()
_API_TOKEN_WRITE = os.environ.get("MARJIO_API_TOKEN_WRITE", "").strip()
_UI_PATHS = {"/", "/m", "/index.html", "/mobile.html"}

# Token scope'ları (v2.2.8): MARJIO_API_TOKEN = admin (tam yetki,
# geriye uyumlu); _READ = sadece GET; _WRITE = GET + normal yazma.
# Admin kapsamı gerektiren yazma yüzeyleri:
_ADMIN_WRITE_PREFIXES = (
    "/api/settings", "/api/backup", "/api/backups", "/api/admin",
    "/api/snapshots", "/api/mcp", "/api/custom-tools",
    "/api/quarantine", "/api/bots", "/api/jobs",
    "/api/capability/install", "/api/conversations-import",
    # S30/F2 — onay jetonu yalnızca admin tarafından üretilebilir; S31/F3 —
    # global mod değişimi write scope ile yapılamaz.
    "/api/tools/approve", "/api/policy/mode",
    # Profil değiştirme admin işi — write scope ile paket düşürülemez
    "/api/profile",
)
# Read scope'a kapalı GET'ler (veri sızıntısı yüzeyi):
_ADMIN_READ_BLOCK = ("/api/backups/", "/api/conversations-export")


def _api_scopes() -> dict[str, str]:
    scopes: dict[str, str] = {}
    if _API_TOKEN:
        scopes[_API_TOKEN] = "admin"
    if _API_TOKEN_WRITE:
        scopes[_API_TOKEN_WRITE] = "write"
    if _API_TOKEN_READ:
        scopes[_API_TOKEN_READ] = "read"
    return scopes


def _scope_allows(scope: str, method: str, path: str) -> bool:
    if scope == "admin":
        return True
    if method in ("GET", "HEAD", "OPTIONS"):
        if scope == "read" and path.startswith(_ADMIN_READ_BLOCK):
            return False
        return True
    if scope == "read":
        return False
    return not path.startswith(_ADMIN_WRITE_PREFIXES)


_SCOPES = _api_scopes()


@app.middleware("http")
async def _local_guard(request, call_next):
    from urllib.parse import urlparse
    host = urlparse("//" + request.headers.get("host", "")).hostname or ""
    if host.lower() not in _LOCAL_HOSTS:
        return JSONResponse({"detail": "Yetkisiz host"}, status_code=403)
    tok = (request.headers.get("x-marjio-token")
           or request.query_params.get("token")
           or request.cookies.get("marjio_token") or "")
    scope = next((s for t, s in _SCOPES.items()
                  if hmac.compare_digest(tok, t)), None) if _SCOPES else None
    # S31/F3 — scope'u istek bağlamına taşı; chat mode override'ı ve
    # araç kapıları aynı kapsamı görsün.
    _scope_token = _tools_mod.REQUEST_SCOPE.set(scope)
    try:
        if _SCOPES and request.url.path.startswith("/api/"):
            if scope is None:
                return JSONResponse({"detail": "Token gerekli"},
                                    status_code=401)
            if not _scope_allows(scope, request.method, request.url.path):
                return JSONResponse(
                    {"detail": f"Yetki yetersiz (scope: {scope})"},
                    status_code=403)
        resp = await call_next(request)
        # Statik JS/CSS de no-cache — WebView2 eski modülü cache'leyip
        # index.html ile karışık sürüm yüklemesin (bozuk görünüm).
        if request.url.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-cache"
        # Token modunda UI sayfası cookie bırakır — aynı-origin fetch,
        # EventSource ve form istekleri bunu otomatik taşır.
        # S33/F5 — cookie yalnızca admin token değil, isteği doğrulayan
        # herhangi bir token olur; aksi halde read/write token modunda UI
        # kendi API'sine 401 alır.
        if _SCOPES and request.url.path in _UI_PATHS:
            cookie_token = tok if scope else _API_TOKEN
            if cookie_token:
                resp.set_cookie("marjio_token", cookie_token,
                                httponly=True, samesite="strict")
        return resp
    finally:
        _tools_mod.REQUEST_SCOPE.reset(_scope_token)

@app.middleware("http")
async def _profile_guard(request, call_next):
    """Profil gating (ürünleşme backlog'u): core/business/pro.

    /api/* yolu profilin minimum katmanının altındaysa 403 —
    UI gizlese bile API doğrudan kapalı. /api/profile kendisi
    her profile açık (UI bilgisi için)."""
    path = request.url.path
    if path.startswith("/api/") and not profile.api_allowed(path):
        return JSONResponse(
            {"detail": f"Bu özellik '{profile.current()}' profiline "
                       "dahil değil"},
            status_code=403)
    return await call_next(request)


@app.middleware("http")
async def _perf_log(request, call_next):
    """R5 — 1sn üstü API isteklerini data/perf.log'a yaz.

    Açılışta/UI'da takılan endpoint'i görünür kılar; sadece yavaş
    istekler loglanır, normal trafik sessiz kalır."""
    if not request.url.path.startswith("/api/"):
        return await call_next(request)
    t0 = time.perf_counter()
    try:
        resp = await call_next(request)
    finally:
        ms = (time.perf_counter() - t0) * 1000
        if ms > 1000:
            try:
                from marjio.core.rotate import rotate_if_big
                rotate_if_big(DATA / "perf.log", 2 * 1024 * 1024, keep=2)
                with open(DATA / "perf.log", "a",
                          encoding="utf-8") as f:
                    f.write(f"{time.strftime('%F %T')} "
                            f"{ms:.0f}ms {request.url.path}\n")
            except Exception:
                pass
    return resp

# --- Rate limiting (v2.2.8) -------------------------------------------------
# /api/chat* ve /api/tools/* için IP başına kayan-pencere limiti.
# Bellek-içi; amaç bozuk istemcinin backend'i boğmasını engellemek.
# TestClient (host=testserver / client=testclient) muaf — test suite'i
# yüzlerce istek atar, limit onları bozmasın.
from marjio.core.ratelimit import RateLimiter            # noqa: E402

_RATE_LIMITER = RateLimiter()
_RATE_RULES = (("/api/chat", 60, 60.0), ("/api/tools", 120, 60.0))


@app.middleware("http")
async def _rate_limit(request, call_next):
    path = request.url.path
    for prefix, limit, window in _RATE_RULES:
        if not path.startswith(prefix):
            continue
        host_hdr = request.headers.get("host", "")
        client_host = request.client.host if request.client else ""
        if "testserver" in host_hdr or client_host == "testclient":
            break
        key = client_host or host_hdr or "?"
        ok, retry = _RATE_LIMITER.allow(f"{key}:{prefix}", limit, window)
        if not ok:
            return JSONResponse(
                {"detail": "İstek limiti aşıldı — birazdan tekrar dene"},
                status_code=429,
                headers={"Retry-After": str(int(retry) + 1)})
        break
    return await call_next(request)


engine = PolicyEngine()
journal = Journal(DATA / "journal.jsonl")
memory = MemoryStore(DATA / "memory.json")
conversations = ConversationStore(DATA / "conversations.json")
workspaces = WorkspaceRegistry(DATA / "workspaces.json")
models = ModelInventory(DATA / "models.json")
llm = LlamaCppServer()
ollama = OllamaServer()
media = MediaService()
from marjio.core.social import SocialService  # noqa: E402
social = SocialService(journal=lambda *a, **k: journal.append(*a, **k))

def _content_chat_fn(messages: list[dict]) -> str:
    """İçerik hattının caption üretimi için tek-atış model çağrısı.
    Model kapalıysa/boş dönerse "" — pipeline deterministik
    yedek metne düşer."""
    try:
        st = llm.status()
        if not st.get("reachable"):
            return ""
        r = llm.chat(messages, temperature=0.8, max_tokens=900)
        return str(r.get("reply") or "") if r.get("ok") else ""
    except Exception:
        return ""

try:
    from marjio.core import websearch as _websearch_mod
    from marjio.core.social.drafts import DraftStore
    from marjio.core.social.pipeline import (ContentPipeline,
                                                 set_pipeline)
    draft_store = DraftStore(social.store.dir)
    content_pipeline = ContentPipeline(
        social,
        search=getattr(_websearch_mod, "websearch", None),
        chat_fn=_content_chat_fn,
        media=media,
        drafts=draft_store,
        journal=lambda *a, **k: journal.append(*a, **k))
    set_pipeline(content_pipeline)
except Exception:  # noqa: BLE001 — hat hattı opsiyonel, uygulama açılır
    content_pipeline = None
    draft_store = None
from marjio.core.connections import ConnectionStore  # noqa: E402
connections = ConnectionStore()
_interrupted = task_queue.recover()
if _interrupted:
    journal.append("system",
                   f"Kuyrukta {_interrupted} kesintiye uğramış iş 'interrupted' yapıldı")
    # Video işleri aynı argümanlarla otomatik yeniden başlat
    for t in task_queue.list(status="interrupted"):
        if t.get("kind") == "video":
            p = t.get("payload") or {}
            if p.get("job_id") and p.get("args"):
                r = media.resume_video(p["job_id"], p["args"], t["id"])
                if r.get("ok"):
                    task_queue.mark_running(t["id"])
                    journal.append("media",
                                   f"Video işi yeniden başlatıldı: {p['job_id']}",
                                   data={"task_id": t["id"]})
# Model destekli sohbet turları da kalıcı kayıtta — süreç kesilirse
# 'running' kalanlar 'interrupted' olur; otomatik devam dosyanın
# sonunda (_resume_agent_runs) zamanlanır.
_agent_interrupted = agentruns.runs.recover()
for _r in _agent_interrupted:
    journal.append("system",
                   f"Kesinti sonrası yarım kalan ajan çalışması: "
                   f"{(_r.get('message') or '')[:100]}",
                   data={"run_id": _r["id"],
                         "resume_count": _r.get("resume_count")})
try:
    agentruns.runs.prune()
except Exception:
    pass
tools = ToolLayer(engine, journal)
settings = SettingsStore(DATA / "settings.json")
from marjio.core.persona import PersonaStore  # noqa: E402
from marjio.core import notify as _notify      # noqa: E402
from marjio.core import planner                  # noqa: E402
from marjio.core.reminders import (            # noqa: E402
    ReminderStore, norm_special, special_days, special_label,
    special_names)
persona = PersonaStore(DATA / "persona.json")
tools.on_code_delta = persona.note_code_delta

def _forget_memory_impl(query: str) -> list[dict]:
    """forget_memory aracının depo tarafı — persona + memory'de
    metin/id eşleşmesi arar, eşleşenleri siler, silinenleri döner."""
    q = (query or "").strip().lower()
    if not q:
        return []
    removed: list[dict] = []
    for e in persona.entries(limit=500):
        text = str(e.get("text") or "")
        if q in text.lower() or str(e.get("id", "")).startswith(q):
            if persona.forget(e["id"]):
                removed.append({"store": "persona", "id": e["id"],
                                "text": text[:120]})
    for e in memory.recall(limit=500):
        content = str(e.get("content") or "")
        if q in content.lower() or str(e.get("id", "")).startswith(q):
            if memory.forget(e["id"]):
                removed.append({"store": "memory", "id": e["id"],
                                "text": content[:120]})
    return removed

tools.forget_memory_fn = _forget_memory_impl
from marjio.core.embeddings import embedder  # noqa: E402
_embed_path = settings.get("models", "embed_model",
                           embedder.model_path)
if _embed_path:
    embedder.model_path = str(_embed_path)
embedder.ngl = int(settings.get("models", "embed_ngl", 0) or 0)
embedder.start()  # arşiv backfill işçisini başlat
from marjio.core import reminders as _rem_mod  # noqa: E402
_rem_mod.set_custom_days_source(
    lambda: settings.get("takvim", "custom_days", []))
reminders = _rem_mod.ReminderStore(DATA / "reminders.json")
from marjio.core import watchfolders as _watchfolders
from marjio.core import loadwatch as _loadwatch
from marjio.core import clipboard as _clipboard
from marjio.core import botbridge as _bots
from marjio.core import snapshots as _snaps
from marjio.core import events as _events
_BOOT_TS = time.time()          # bu oturumun başlangıcı (uptime)
_LOC_CACHE: dict[str, Any] = {"ts": 0.0, "count": 0}
_TESTS_CACHE: dict[str, Any] = {"ts": 0.0, "stats": {}}

def _loc_count() -> int:
    """Kaynak kodu satır sayısı — 5 dk'da bir yeniden sayılır."""
    if time.time() - _LOC_CACHE["ts"] < 300 and _LOC_CACHE["count"]:
        return _LOC_CACHE["count"]
    try:
        total = 0
        for p in (Path(__file__).resolve().parents[2]).rglob("*"):
            if p.suffix in (".py",) and "__pycache__" not in str(p) \
                    and p.is_file():
                lines = None
                for _try in range(2):
                    try:
                        lines = sum(1 for _ in
                                    p.open(encoding="utf-8",
                                           errors="replace"))
                        break
                    except OSError:
                        if _try == 0:
                            time.sleep(0.05)   # yazım anında kilitli
                        # ikinci denemede de olmazsa dosya atlanır
                if lines is not None:
                    total += lines
        html = Path(__file__).resolve().parents[1] / "web" / "index.html"
        if html.exists():
            total += sum(1 for _ in
                         html.open(encoding="utf-8", errors="replace"))
        _LOC_CACHE.update(ts=time.time(), count=total)
        return total
    except OSError:
        return _LOC_CACHE["count"]

def _test_stats() -> dict:
    """pytest geçmişi — tests/conftest.py her koşuda JSONL'e yazar."""
    if time.time() - _TESTS_CACHE["ts"] < 60:
        return _TESTS_CACHE["stats"]
    path = DATA / "test_history.jsonl"
    total = passed = failed = runs = 0
    try:
        for line in path.read_text(encoding="utf-8").splitlines()[-200:]:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            runs += 1
            total += r.get("total", 0)
            passed += r.get("passed", 0)
            failed += r.get("failed", 0) + r.get("errors", 0)
    except OSError:
        pass
    _TESTS_CACHE.update(ts=time.time(),
                        stats={"runs": runs, "total": total,
                               "passed": passed, "failed": failed})
    return _TESTS_CACHE["stats"]
SCHEMA_GROUPS = list(SCHEMA.keys())

# Kayıtlı yetki modu açılışta da geçerli olsun
try:
    engine.set_mode(PermissionMode(
        str(settings.get("policy", "mode", "kisitli"))))
except Exception:
    pass

# Canlı işlem durumları — arayüz /api/activity ile yoklar.
_ACTIVITIES: dict[str, dict] = {}
_ACTIVITY_LOCK = threading.Lock()

def _activity(key: str, text: str) -> None:
    with _ACTIVITY_LOCK:
        _ACTIVITIES[key] = {"text": text, "ts": time.time()}

def _activity_done(key: str) -> None:
    with _ACTIVITY_LOCK:
        _ACTIVITIES.pop(key, None)

MODELS_DIR = Path.home() / ".marjio" / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)
# Model dosyalarının yaşadığı kökler: NVMe (büyük/derin) + harici disk
MODEL_ROOTS = [
    r"C:\JarvisCore\models",
    r"E:\JarvisCoreModels\gguf",
]

# ---------- şemalar ----------

# Faz C3 — şemalar server/schemas.py'de; eski import yolları korunur.
from .schemas import (  # noqa: F401
ChatIn, ProjectIn, TaskIn, TaskStatusIn, ModeIn, ActionIn, ModelAddIn, ModelStartIn, ToolCallIn, TtsIn, TranscribeIn, VideoIn, ImageIn)

# ---------- onay bekleyen arac cagrilari (paylasilan) ----------

_pending_tools: list[dict] = []   # onay bekleyen araç çağrıları (kuyruk)
_PENDING_LOCK = threading.RLock()  # kuyruk mutasyonları (SSE thread'leri
                                   # + istek thread'leri çakışabilir)
_PENDING_FILE = DATA / "pending_approvals.json"

from marjio.server.pending import (  # noqa: E402
    _approve_pending, _exec_pending_kw, _pending_load, _pending_pop,
    _pending_prune, _pending_save, _pending_summary, _reject_pending,
)
_pending_load()

# ---------- politika (modelops.py) ----------

from marjio.server.modelops import (  # noqa: E402,F401
    _active_model, _apply_all_settings, _apply_settings, _ctx_fit_warning,
    _find_model, _get_active_id, _journal_decision, _kv_args,
    _list_models_reply, _load_args, _model_fit_warning, _offload_args,
    _ollama_model_name, _on_startup_comfyui, _proactive_context,
    _proactive_items, _set_active_id, _set_autostart, _stt_lang,
    _suggestions, _switch_model, _temporal_recall, _tts_voice,
    _unfinished_checkpoints,
    _vision_args, startup_comfyui,
)

# ---------- hatırlatıcılar / bildirimler / onay ----------

# ---------- hatırlatmalar + bildirimler routes/reminders.py'de ----------
from marjio.server.routes import reminders as _rem_routes  # noqa: E402
app.include_router(_rem_routes.router)

# ---------- sistem endpoint'leri routes/system.py'de ----------
from marjio.server.routes import system as _sys_routes  # noqa: E402
app.include_router(_sys_routes.router)

# ---------- bot/admin endpoint'leri routes/{bots,admin}'de ----------
from marjio.server.routes import bots as _bots_routes  # noqa: E402
from marjio.server.routes import admin as _admin_routes  # noqa: E402
from marjio.server.routes import context as _ctx_routes  # noqa: E402
from marjio.server.routes import agentruns as _ar_routes  # noqa: E402
from marjio.server.routes import releases as _rel_routes  # noqa: E402
from marjio.server.routes import intentsuggest as _is_routes  # noqa: E402
from marjio.server.routes import onboarding as _onb_routes  # noqa: E402
app.include_router(_bots_routes.router)
app.include_router(_admin_routes.router)
app.include_router(_ctx_routes.router)
app.include_router(_ar_routes.router)
app.include_router(_rel_routes.router)
app.include_router(_is_routes.router)
app.include_router(_onb_routes.router)

# ---------- proje/arsiv/karantina routes/{projects,archive,quarantine}'da ----------
from marjio.server.routes import projects as _proj_routes  # noqa: E402
from marjio.server.routes import archive as _arch_routes  # noqa: E402
from marjio.server.routes import quarantine as _quar_routes  # noqa: E402
app.include_router(_proj_routes.router)
app.include_router(_arch_routes.router)
app.include_router(_quar_routes.router)
# chat/_impl.py _create_project'i _srv uzerinden bekler (modul tasinirken
# app.py'den routes/projects'e tasinmisti) — geriye donuk alias.
_create_project = _proj_routes._create_project

# ---------- MCP + skill'ler routes/{mcp,skills}'de ----------
from marjio.server.routes import mcp as _mcp_routes  # noqa: E402
from marjio.server.routes import skills as _skills_routes  # noqa: E402
app.include_router(_mcp_routes.router)
app.include_router(_skills_routes.router)

# ---------- modeller routes/models'de ----------
from marjio.server.routes import models as _models_routes  # noqa: E402
app.include_router(_models_routes.router)

# ---------- medya routes/media'da ----------
from marjio.server.routes import media as _media_routes  # noqa: E402
app.include_router(_media_routes.router)

# ---------- sosyal medya routes/social'da ----------
from marjio.server.routes import social as _social_routes  # noqa: E402
app.include_router(_social_routes.router)

# ---------- hesap bağlantıları routes/connections'da ----------
from marjio.server.routes import connections as _conn_routes  # noqa: E402
app.include_router(_conn_routes.router)
# sohbet akışı video kare çıkarımını kullanır — routes/media'dan geri al
from marjio.server.routes.media import (  # noqa: E402
    _extract_video_frames, _video_intent_path)

# ---------- arac kesfi/gorev routes/{customtools,discovery,tasks}'de ----------
from marjio.server.routes import customtools as _ct_routes  # noqa: E402
from marjio.server.routes import discovery as _disc_routes  # noqa: E402
from marjio.server.routes import tasks as _tasks_routes  # noqa: E402
app.include_router(_ct_routes.router)
app.include_router(_disc_routes.router)
app.include_router(_tasks_routes.router)

# ---------- arac cagrisi routes/tools'da ----------
from marjio.server.routes import tools as _tools_routes  # noqa: E402
app.include_router(_tools_routes.router)

# ---------- onay endpoint'leri routes/approvals'da ----------
from marjio.server.routes import approvals as _appr_routes  # noqa: E402
app.include_router(_appr_routes.router)

# ---------- arayuz endpoint'leri routes/ui'da ----------
from marjio.server.routes import ui as _ui_routes  # noqa: E402
app.include_router(_ui_routes.router)

# ---------- bildirimler routes/reminders.py'de ----------
# Sesli anons katmanı server/voice.py'de (v2.1.10 bölünmesi) —
# mevcut isimler korunur: _voice_say/_voice_brief/_reminder_sound.
from marjio.server.voice import (  # noqa: E402
    reminder_sound as _reminder_sound,
    voice_brief as _voice_brief,
    voice_replay_pending as _voice_replay_pending,
    voice_say as _voice_say,
)
from marjio.server.replies import (  # noqa: E402
    _brief_reply,
    _checkpoint_reply,
    _model_status_reply,
    _report_reply,
    _weekly_report,
    _wt_reply,
    _dod_reply,
)
from marjio.server.scheduler import (  # noqa: E402
    _daily_claim,
    _fire_reminder,
    _maybe_checkpoint_reminder,
    _reminder_loop,
    _research_query,
    _scan_watch_code_files,
    _self_improve_scan,
    _video_done_hook,
    _weather_now,
)

def _gpu_busy_reply(force: bool = False) -> dict | None:
    """Auto-pause: GPU eşik üstündeyse ağır işi erteleme yanıtı.

    force=True (kullanıcı açıkça zorlarsa) kapıyı atlar.
    """
    if force or not _loadwatch.is_busy():
        return None
    st = _loadwatch.status()
    return {"reply": (f"⏸ GPU meşgul ({st.get('util',0)}% kullanım) — "
                      "ağır iş ertelendi. Oyun/yük bitince tekrar dene "
                      "veya 'zorla' de."),
            "backend": "medya", "gpu_busy": True}

# pytest altında scheduler/ses yan etkileri kapalı — testler gerçek
# data/ dosyalarına yazmasın, hoparlörden ses çalmasın (v2.2.21).
_IN_PYTEST = "pytest" in sys.modules
if not _IN_PYTEST:
    _reminder_thread = threading.Thread(target=_reminder_loop,
                                         daemon=True,
                                         name="reminder-scheduler")
    _reminder_thread.start()
    # Açılış kaydı — hangi PID'nin scheduler'ları çalıştırdığı journal'dan
    # doğrulanabilir (hayalet süreç / çift backend ayırt etme için).
    journal.append("system", "Backend açıldı",
                   data={"pid": os.getpid(), "version": APP_VERSION,
                         "surface": os.environ.get("MARJIO_SURFACE", "?")})
    # Yarım kalan ses istekleri (restart'ta ölen synth thread'leri) bir kez
    # tekrarlanır — voice_queue.json 15 dk'dan genç kayıtları tutar.
    threading.Thread(target=_voice_replay_pending, daemon=True,
                     name="voice-replay").start()
try:
    _clipboard.start()
except Exception:
    pass  # tkinter yoksa/GUI kapalıysa pano dinleyicisi sessizce kapalı

def _mode_enum(value: str):
    from marjio.policy.model import PermissionMode
    return PermissionMode(value)

# ---------- araçlar ----------

_TOOL_MAP = {
    "read_file": lambda t, b: t.read_file(b.path or "", approved=b.approved),
    "list_dir": lambda t, b: t.list_dir(b.path or ".", approved=b.approved),
    "write_file": lambda t, b: t.write_file(b.path or "", b.content or "",
                                           approved=b.approved),
    "run_command": lambda t, b: t.run_command(b.command or "", cwd=b.cwd,
                                            timeout=b.timeout,
                                            approved=b.approved),
    "search_files": lambda t, b: t.search_files(b.path or ".", b.pattern or "*",
                                               approved=b.approved),
    "fetch_url": lambda t, b: t.fetch_url(b.url or "", approved=b.approved,
                                         timeout=b.timeout),
    "browser_observe": lambda t, b: t.browser_observe(
        b.url or "", approved=b.approved, timeout=b.timeout),
    "edit_file": lambda t, b: t.edit_file(b.path or "", b.old or "",
                                        b.new or "",
                                        replace_all=b.replace_all,
                                        approved=b.approved),
    "git": lambda t, b: t.git(b.path or ".", b.sub or "status",
                              extra=b.extra or "", approved=b.approved),
    "web_search": lambda t, b: t.web_search(
        b.query or b.pattern or "", approved=b.approved),
    "multi_edit": lambda t, b: t.multi_edit(b.path or "",
                                          b.edits or [],
                                          approved=b.approved),
    "grep_code": lambda t, b: t.grep_code(
        b.path or ".", b.pattern or "", file_glob=b.file_glob or "*",
        approved=b.approved),
    "python_exec": lambda t, b: t.python_exec(b.code or "",
                                            approved=b.approved),
    "apply_patch": lambda t, b: t.apply_patch(b.patch or "",
                                              approved=b.approved),
    "create_dir": lambda t, b: t.create_dir(b.path or "",
                                            approved=b.approved),
    "delete_path": lambda t, b: t.delete_path(b.path or "",
                                              approved=b.approved),
    "memory_search": lambda t, b: t.memory_search(
        b.query or b.pattern or "", semantic=b.semantic,
        approved=b.approved),
    "forget_memory": lambda t, b: t.forget_memory(
        b.query or b.pattern or "", approved=b.approved),
    "job_status": lambda t, b: t.job_status(
        b.job_id or b.path or "", approved=b.approved),
    "quarantine_file": lambda t, b: _quarantine_tool(b),
    "forge_tool": lambda t, b: t.forge_tool(
        (b.arguments or {}).get("name", ""),
        (b.arguments or {}).get("code", ""),
        description=(b.arguments or {}).get("description", ""),
        approved=b.approved),
}

def _quarantine_tool(b) -> Any:
    """Marjio'un kendi karantinaya alma aracı — şüpheli/üçüncü
    taraf dosyayı taramaya gönderir; temizse otomatik onaylanır,
    bulguluysa kullanıcı onayı bekler."""
    src = b.path or b.pattern or ""
    if not src:
        return {"ok": False, "error": "path gerekli"}
    res = quarantine.submit(src, origin="marjio-otomatik")
    if res.get("ok"):
        rec = res["record"]
        journal.append("security",
                       f"Otomatik karantina: {rec['name']} "
                       f"({rec['verdict']})", data={"id": rec["id"]})
    return res

# ---------- günlük routes/system.py'de ----------

# ---------- canlı işlem durumu routes/system.py'de ----------

# ---------- dosya gezgini + ayarlar routes/files, routes/settings'de ----------
from marjio.server.routes import files as _files_routes  # noqa: E402
from marjio.server.routes import settings as _set_routes  # noqa: E402
app.include_router(_files_routes.router)
app.include_router(_set_routes.router)

# ---------- arayüz ----------

WEB = ROOT / "src" / "marjio" / "web"
# --- Sohbet oturumları -------------------------------------------------------

app.mount("/static", StaticFiles(directory=WEB), name="static")

# Q7 — açılışta veri şeması migrasyonu (her adımdan önce yedek alınır).
# pytest altında/bozuk veride uygulama açılmaya devam eder; hata journal'a
# yazılır ve /api/update/check üzerinden görünür.
_MIGRATION_RESULT = None

def _pre_migrate_backup(root, version):
    """Q7/S6/S36 — her migrasyon adımı öncesi tüm veri dizinini zip'ler.

    Eskiden yalnızca `settings.json` kopyalanıyordu ve ilgisiz
    `MARJIO_SKIP_COMFY_START` env var'ı yedeği tamamen atlardı.
    """
    import os as _os
    if _os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    from marjio.core.migrations import zip_backup
    try:
        return zip_backup(Path(root), version)
    except Exception as exc:
        try:
            journal.append("system", f"Migrasyon yedeği alınamadı: {exc}")
        except Exception:
            pass
        return None

try:
    from marjio.core.migrations import migrate as _migrate_data
except ImportError:
    _migrate_data = None
import os as _os_env  # noqa: E402

if _migrate_data is not None and not _os_env.environ.get("PYTEST_CURRENT_TEST"):
    try:
        _MIGRATION_RESULT = _migrate_data(DATA, backup_fn=_pre_migrate_backup)
        if _MIGRATION_RESULT.get("error"):
            journal.append("system",
                           f"Veri migrasyonu hatası: {_MIGRATION_RESULT['error']}")
    except Exception as _me:
        try:
            journal.append("system", f"Veri migrasyonu hatası: {_me}")
        except Exception:
            pass

_apply_all_settings()

# ---------- niyet/web/hafıza endpoint'leri routes/research'de ----------
# ---------- cekirdek endpoint'ler routes/status'da ----------
from marjio.server.routes import status as _status_routes  # noqa: E402
from marjio.server.routes import research as _research_routes  # noqa: E402
app.include_router(_status_routes.router)
app.include_router(_research_routes.router)

# ---------- harici entegrasyonlar routes/integrations'da ----------
from marjio.server.routes import integrations as _int_routes  # noqa: E402
app.include_router(_int_routes.router)

# ---------- WhatsApp koprusu routes/whatsapp'da ----------
from marjio.server.routes import whatsapp as _wa_routes  # noqa: E402
app.include_router(_wa_routes.router)

# ---------- sohbet routes/chat'de ----------
from marjio.server.routes import chat as _chat_routes  # noqa: F401
app.include_router(_chat_routes.router)
# C1: _impl artık kendi modülünde; eski app global isimlerini koru.
for _name in ('DEBATE_ROLES', 'SLASH_COMMANDS', 'SwarmIn', 'TEAM_ROLES', 'TeamIn', '_DEFAULT_CONV_ID', '_HELP_TEXT', '_REM_MUT_STRIP_RE', '_RULES_CACHE', '_WEEKDAY_ABBR', '_WEEKDAY_TR', '_chat_impl', '_compress_history', '_dispatch_intent', '_escalation_candidates', '_escalation_target', '_est_tokens', '_format_tool_result', '_format_tool_result_raw', '_hatirlat_command', '_mcp_invoke', '_mcp_missing', '_mcp_text', '_norm_special', '_parse_subtasks', '_persist_chat', '_project_rules', '_register_mcp_tools', '_reminder_mutation', '_reminder_when', '_req_mode_token', '_resolve_conv_id', '_route_model', '_ruh_command', '_rule_reply', '_run_plan', '_run_swarm', '_run_team', '_schedule_reminder_intent', '_sources_from_result', '_split_first_arg', '_tool_reply', '_verify_python', 'chat', 'chat_stream', 'datetime', 'swarm', 'swarm_stream', 'team', 'team_stream', 'timedelta'):
    if _name not in globals():
        globals()[_name] = getattr(_chat_routes, _name)
  # noqa: E402,F401 — exec app global'lerine yazar

# routes/* _srv uzerinden eristigi chat isimleri — app modulunde __getattr__
# ile routes/chat'e delege edilir (ornegin _pending_tools rebound guvenli).

# ---------- kesinti sonrasi otomatik devam (agentruns) ---------------------
# Sohbet route'lari yuklendikten sonra zamanlanir: 'interrupted' kalan
# model calismalarini arka planda devam ettirir.

_AGENT_RESUME_DELAY = 30.0   # sn — sunucu yerlesmeden baslama


@app.on_event("startup")
def _on_startup_jobs_recover() -> None:
    """S35/F6 — yarim kalan isleri yalnizca gerçek açılışta isaretle.

    Modül import'unda yapılırsa testler/CLI/ikinci süreç aktif sunucunun
    'running' islerini sessizce 'interrupted' yapardı.
    """
    try:
        from marjio.core import jobs as _jobs_mod
        _jobs_mod.recover_interrupted()
    except Exception:
        pass


def _resume_agent_run(r: dict) -> None:
    """Tek yarim kalan calismayi orijinal istekle yeniden calistirir."""
    msg = (r.get("message") or "").strip()
    rid = r.get("id")
    if not msg:
        agentruns.runs.finish(rid, ok=False, error="bos istek")
        return
    body = ChatIn(message=msg, project_id=r.get("project_id"),
                  conversation_id=r.get("conversation_id"),
                  model=r.get("model"), resume_run_id=rid)
    journal.append("system",
                   f"Kesinti sonrasi is otomatik devam ediyor: {msg[:80]}",
                   data={"run_id": rid})
    _notify.toast("Marjio", "Yarim kalan is devam ettiriliyor...")
    try:
        res = _persist_chat(body, _chat_impl(body))
        reply = (res.get("reply") or "(bos yanit)")[:400]
        reminders.notify("Otomatik devam", reply, kind="agent")
        journal.append("chat", f"[otomatik-devam] {msg[:160]}",
                       data={"run_id": rid, "ok": True})
    except Exception as e:  # noqa: BLE001 — isci siniri: bildirime yaz
        reminders.notify("Otomatik devam", f"Hata: {e}", kind="agent")
        journal.append("system", f"Otomatik devam hatasi: {e}",
                       data={"run_id": rid, "ok": False})
    finally:
        # Erken deterministik donuslerde yeni kayit acilmaz — eski kayit
        # 'interrupted' kalmasin diye kapat (yeni kayit actiysa zaten
        # 'resumed' isaretlenmistir).
        try:
            cur = agentruns.runs.get(rid)
            if cur and cur.get("status") == "interrupted":
                agentruns.runs.finish(rid, ok=True)
        except Exception:
            pass

def _resume_agent_runs() -> None:
    """Boot'ta 'interrupted' ajan calismalarini sirayla surdurur."""
    try:
        if not settings.get("agent", "auto_resume", True):
            journal.append("system", "Otomatik devam kapali "
                           "(agent.auto_resume=false)")
            return
    except Exception:
        pass
    runs = agentruns.runs.list(status="interrupted")
    if not runs:
        return
    _notify.toast("Marjio",
                  f"{len(runs)} yarim kalan is bulundu — devam ediliyor")
    for r in runs:
        if int(r.get("resume_count") or 0) >= agentruns.MAX_RESUME_COUNT:
            agentruns.runs.finish(r["id"], ok=False,
                                  error="Otomatik devam limiti asildi")
            reminders.notify(
                "Otomatik devam",
                f"'{(r.get('message') or '')[:80]}' defalarca "
                "kesintiye ugradi — manuel devam gerekiyor",
                kind="agent")
            continue
        from marjio.core import jobs as _jobs
        _jobs.start("agent-resume",
                    f"Otomatik devam: {(r.get('message') or r['id'])[:60]}",
                    _resume_agent_run, r)
        time.sleep(3)   # ardisik resume'lar model yuklemesini cakisirtmasin

threading.Timer(_AGENT_RESUME_DELAY, _resume_agent_runs).start()
