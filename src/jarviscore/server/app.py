"""FastAPI uygulaması — JarvisCore v0.1 çekirdek API'si.

Tüm dış etki üreten istekler PolicyEngine'den geçer; kararlar günlük'e
yazılır. Çalıştırma: `uvicorn jarviscore.server.app:app --port 8765`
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

from jarviscore.core.conversations import ConversationStore          # noqa: E402
from jarviscore.core.journal import Journal                      # noqa: E402
from jarviscore.core.memory import MemoryStore                   # noqa: E402
from jarviscore.core.models import (                             # noqa: E402
    HardwareProbe, LlamaCppServer, ModelInventory, OllamaServer,
)
from jarviscore.core.media import MediaService                     # noqa: E402
from jarviscore.core.orchestrator import (                          # noqa: E402
    MAX_TOOL_ROUNDS, compress_agent_messages, devam_note,
    model_messages, normalize_path, parse_model_tool_call, rule_intent,
    run_agent, verify_claims,
)
from jarviscore.core.quarantine import quarantine                   # noqa: E402
from jarviscore.core.taskqueue import queue as task_queue           # noqa: E402
from jarviscore.core import agentruns                               # noqa: E402
from jarviscore.core.archive import archive                         # noqa: E402
from jarviscore.core import customtools                             # noqa: E402
from jarviscore.core import skillpacks                              # noqa: E402
from jarviscore.core.mcp import mcp as _mcp                          # noqa: E402
from jarviscore.core import tooldiscovery                            # noqa: E402
from jarviscore.core.scaffold import scaffold_project, starter_tasks  # noqa: E402
from jarviscore.core.settings import SCHEMA, SettingsStore         # noqa: E402
from jarviscore.core.tools import ToolLayer                        # noqa: E402
from jarviscore.core import tools as _tools_mod                    # noqa: E402
from jarviscore.core.workspace import WorkspaceRegistry          # noqa: E402
from jarviscore.policy.engine import PolicyEngine                # noqa: E402
from jarviscore.policy.model import (                            # noqa: E402
    Action, ActionType, PermissionMode)

DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
SESSION_FILE = DATA / "chat_session.json"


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

from jarviscore import __version__ as APP_VERSION

app = FastAPI(title="JarvisCore", version=APP_VERSION)

# --- Yerel güvenlik ---------------------------------------------------------
# DNS rebinding koruması: Host başlığı yalnızca localhost alias'larına
# izin verir; başka bir domain 127.0.0.1'e çözülse bile API'ye erişemez.
# İsteğe bağlı token: JARVIS_API_TOKEN env varsa /api/* için
# X-Jarvis-Token header, ?token= veya jarvis_token cookie'si gerekir.
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
_API_TOKEN = os.environ.get("JARVIS_API_TOKEN", "").strip()
_UI_PATHS = {"/", "/m", "/index.html", "/mobile.html"}


@app.middleware("http")
async def _local_guard(request, call_next):
    from urllib.parse import urlparse
    host = urlparse("//" + request.headers.get("host", "")).hostname or ""
    if host.lower() not in _LOCAL_HOSTS:
        return JSONResponse({"detail": "Yetkisiz host"}, status_code=403)
    if _API_TOKEN and request.url.path.startswith("/api/"):
        tok = (request.headers.get("x-jarvis-token")
               or request.query_params.get("token")
               or request.cookies.get("jarvis_token") or "")
        if not hmac.compare_digest(tok, _API_TOKEN):
            return JSONResponse({"detail": "Token gerekli"},
                                status_code=401)
    resp = await call_next(request)
    # Statik JS/CSS de no-cache — WebView2 eski modülü cache'leyip
    # index.html ile karışık sürüm yüklemesin (bozuk görünüm).
    if request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    # Token modunda UI sayfası cookie bırakır — aynı-origin fetch,
    # EventSource ve form istekleri bunu otomatik taşır.
    if _API_TOKEN and request.url.path in _UI_PATHS:
        resp.set_cookie("jarvis_token", _API_TOKEN,
                        httponly=True, samesite="strict")
    return resp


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
                with open(DATA / "perf.log", "a",
                          encoding="utf-8") as f:
                    f.write(f"{time.strftime('%F %T')} "
                            f"{ms:.0f}ms {request.url.path}\n")
            except Exception:
                pass
    return resp


engine = PolicyEngine()
journal = Journal(DATA / "journal.jsonl")
memory = MemoryStore(DATA / "memory.json")
conversations = ConversationStore(DATA / "conversations.json")
workspaces = WorkspaceRegistry(DATA / "workspaces.json")
models = ModelInventory(DATA / "models.json")
llm = LlamaCppServer()
ollama = OllamaServer()
media = MediaService()
from jarviscore.core.social import SocialService  # noqa: E402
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
    from jarviscore.core import websearch as _websearch_mod
    from jarviscore.core.social.drafts import DraftStore
    from jarviscore.core.social.pipeline import (ContentPipeline,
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
from jarviscore.core.connections import ConnectionStore  # noqa: E402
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
from jarviscore.core.persona import PersonaStore  # noqa: E402
from jarviscore.core import notify as _notify      # noqa: E402
from jarviscore.core import planner                  # noqa: E402
from jarviscore.core.reminders import (            # noqa: E402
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
from jarviscore.core.embeddings import embedder  # noqa: E402
_embed_path = settings.get("models", "embed_model",
                           embedder.model_path)
if _embed_path:
    embedder.model_path = str(_embed_path)
embedder.start()  # arşiv backfill işçisini başlat
from jarviscore.core import reminders as _rem_mod  # noqa: E402
_rem_mod.set_custom_days_source(
    lambda: settings.get("takvim", "custom_days", []))
reminders = _rem_mod.ReminderStore(DATA / "reminders.json")
from jarviscore.core import watchfolders as _watchfolders
from jarviscore.core import loadwatch as _loadwatch
from jarviscore.core import clipboard as _clipboard
from jarviscore.core import botbridge as _bots
from jarviscore.core import snapshots as _snaps
from jarviscore.core import events as _events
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

MODELS_DIR = Path.home() / ".jarviscore" / "models"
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
_PENDING_TTL_S = 30 * 60          # 30 dk sonra bekleyen onaylar düşer


def _pending_load() -> None:
    """Restart'ta kaybolmasın diye bekleyen onayları diskten yükle."""
    global _pending_tools
    try:
        raw = json.loads(_PENDING_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            with _PENDING_LOCK:
                _pending_tools = [p for p in raw
                                  if isinstance(p, dict)
                                  and time.time() - float(
                                      p.get("_ts", 0)) < _PENDING_TTL_S]
    except (OSError, ValueError):
        pass


_PENDING_LAST_COUNT = 0


def _pending_save() -> None:
    global _PENDING_LAST_COUNT
    with _PENDING_LOCK:
        try:
            _PENDING_FILE.write_text(
                json.dumps(_pending_tools, ensure_ascii=False, indent=1),
                encoding="utf-8")
        except OSError:
            pass
        # Yeni onay kuyruğa girdiğinde kullanıcıyı haberdar et —
        # uygulama kapalı/odakta değilken bile Windows toast +
        # uygulama bildirimi.
        n = len(_pending_tools)
        if n > _PENDING_LAST_COUNT and n > 0:
            try:
                reminders.notify(
                    "🔐 Onay bekliyor",
                    f"{n} işlem onayınızı bekliyor — sohbette `/onay` "
                    "onaylar, `/reddet` reddeder.", kind="approval")
                _notify.toast("JarvisCore",
                              f"{n} onay bekliyor — /onay veya /reddet")
            except Exception:
                pass
        _PENDING_LAST_COUNT = n


def _pending_prune() -> int:
    """Süresi dolmuş onayları düşür; düşen sayısını döndür."""
    global _pending_tools
    with _PENDING_LOCK:
        now = time.time()
        keep = [p for p in _pending_tools
                if now - float(p.get("_ts", now)) < _PENDING_TTL_S]
        n = len(_pending_tools) - len(keep)
        if n:
            _pending_tools = keep
            _pending_save()
        return n


_pending_load()

def _exec_pending_kw(kw: dict) -> str:
    """Tek bir bekleyen işlemi onaylayıp çalıştırır; özet satırı döner."""
    if kw.get("kind") == "reminder":
        try:
            r = reminders.add(kw["spec"]["text"], kw["spec"]["schedule"])
            nf = reminders.next_fire(r)
            when = nf.strftime("%d.%m %H:%M") if nf else "?"
            return (f"⏰ Hatırlatma kuruldu: \"{r['text'][:80]}\" "
                    f"— sonraki: {when}")
        except Exception as e:
            return f"⚠ Hatırlatma kurulamadı: {e}"
    if kw.get("kind") == "social_post":
        try:
            from jarviscore.core.social.base import PostContent
            c = kw.get("content") or {}
            res = social.post(kw.get("platform") or "",
                              PostContent(
                                  text=c.get("text") or "",
                                  title=c.get("title") or "",
                                  media_paths=c.get("media_paths") or [],
                                  media_urls=c.get("media_urls") or [],
                                  kind=c.get("kind") or "post",
                                  tags=c.get("tags") or []),
                              approved=True)
            if res.ok:
                return (f"📣 Paylaşıldı: {kw.get('platform')} → "
                        f"{res.url or res.post_id}")
            return f"⚠ Paylaşım başarısız: {res.error}"
        except Exception as e:  # noqa: BLE001
            return f"⚠ Sosyal post başarısız: {e}"
    if kw.get("kind") == "content_post":
        try:
            pipe = content_pipeline
            if pipe is None:
                return "⚠ İçerik hattı kullanılamıyor."
            drafts = kw.get("drafts") or {}
            results = pipe.publish(drafts, approved=True,
                                   draft_id=kw.get("draft_id"))
            lines = []
            for p, r in results.items():
                if r.ok:
                    lines.append(f"📣 {p}: {r.url or r.post_id or 'ok'}")
                else:
                    lines.append(f"⚠ {p}: {r.error}")
            return "\n".join(lines) if lines else "⚠ Taslak yok."
        except Exception as e:  # noqa: BLE001
            return f"⚠ İçerik paylaşımı başarısız: {e}"
    body = ToolCallIn(**{**{k: v for k, v in kw.items()
                            if k not in ("kind", "spec")},
                         "approved": True})
    result = _TOOL_MAP[body.tool](tools, body)
    return _format_tool_result(result)


def _approve_pending() -> str:
    """Kuyruktaki tüm bekleyen işlemleri onaylar; özet metin döner."""
    global _pending_tools
    with _PENDING_LOCK:
        _pending_prune()
        if not _pending_tools:
            return ("Onay bekleyen bir işlem yok. `/yardim` ile "
                    "komutlara bakabilirsiniz.")
        pending = list(_pending_tools)
        _pending_tools = []
        _pending_save()
    lines = [_exec_pending_kw(kw) for kw in pending]
    head = (f"✅ {len(pending)} onaylı işlem:" if len(pending) > 1 else "")
    return head + "\n".join(lines)


def _reject_pending() -> str:
    global _pending_tools
    with _PENDING_LOCK:
        _pending_prune()
        if not _pending_tools:
            return "Reddedilecek bekleyen işlem yok."
        n = len(_pending_tools)
        _pending_tools = []
        _pending_save()
    return (f"{n} bekleyen işlem reddedildi." if n > 1
            else "İşlem reddedildi.")


def _pending_pop(idx: int) -> dict | None:
    """idx. bekleyen işlemi kuyruktan çıkarır (onay/red için)."""
    global _pending_tools
    with _PENDING_LOCK:
        _pending_prune()
        if not (0 <= idx < len(_pending_tools)):
            return None
        kw = _pending_tools.pop(idx)
        _pending_save()
        return kw


def _pending_summary() -> list[dict]:
    """UI onay butonları için bekleyen işlemlerin özeti."""
    _pending_prune()
    out = []
    with _PENDING_LOCK:
        items = list(_pending_tools)
    for i, kw in enumerate(items):
        # O3 — neden + risk sınıfı + politika kuralı (varsa)
        why = {"reason": str(kw.get("reason") or "")[:300],
               "risk": str(kw.get("risk") or kw.get("risk_class") or "")[:60],
               "rule": str(kw.get("rule") or kw.get("policy_rule") or "")[:120],
               "diff": str(kw.get("diff") or "")[:600]}
        if kw.get("kind") == "reminder":
            spec = kw.get("spec") or {}
            out.append({"kind": "reminder", "idx": i,
                        "desc": f"⏰ {spec.get('text', '')[:100]}", **why})
        elif kw.get("kind") == "social_post":
            c = kw.get("content") or {}
            out.append({"kind": "social_post", "idx": i,
                        "platform": kw.get("platform"),
                        "desc": f"📣 {kw.get('platform')}: "
                                f"{(c.get('title') or c.get('text') or '')[:100]}",
                        **why})
        elif kw.get("kind") == "content_post":
            plats = ", ".join((kw.get("drafts") or {}).keys())
            out.append({"kind": "content_post", "idx": i,
                        "desc": f"📰 İçerik hattı: "
                                f"{str(kw.get('topic') or '')[:80]}"
                                f" → {plats}",
                        **why})
        else:
            out.append({"kind": "tool", "idx": i,
                        "tool": kw.get("tool"),
                        "desc": (kw.get("path") or kw.get("command")
                                 or kw.get("url") or "")[:120], **why})
    return out


def _checkpoint_reply(arg: str, project_id: str | None = None):
    """`/checkpoint [repo]` — git reposunda otomatik commit noktası.

    Önce salt-okunur git status ile değişiklik var mı bakar; temizse
    komut çalıştırmaz. Değişiklik varsa `git add -A && git commit`
    run_command üzerinden → RUN_COMMAND politika kapısından geçer,
    kısıtlı modda onay ister.
    """
    repo = (arg or "").strip() or "."
    if project_id:
        p = workspaces.get(project_id)
        if p and not re.match(r"^([A-Za-z]:[\\/]|\\\\)", repo):
            repo = str(Path(p["root_path"]) / repo)
    st = tools.git(repo, "status", extra="--porcelain")
    if not st.ok:
        return {"reply": f"Git deposu değil veya erişilemedi: {repo}\n"
                         f"{(st.data.get('output') or st.data.get('error') or '')[:300]}",
                "backend": "arac"}
    if not (st.data.get("output") or "").strip():
        return {"reply": f"✅ `{repo}` temiz — commit'lenecek değişiklik yok.",
                "backend": "arac"}
    ts = time.strftime("%Y-%m-%d %H:%M")
    from jarviscore.core.tools import _git_exe
    git = _git_exe() or "git"
    g = f'"{git}"' if " " in git else git
    cmd = (f'{g} -C "{repo}" add -A && '
           f'{g} -C "{repo}" commit -m "JarvisCore checkpoint {ts}"')
    body = ToolCallIn(tool="run_command", command=cmd)
    result = _TOOL_MAP["run_command"](tools, body)
    out = _format_tool_result(result)
    if result.data.get("pending_approval"):
        with _PENDING_LOCK:
            _pending_tools.append({
                "tool": "run_command", "command": cmd, "_ts": time.time(),
                "reason": str(result.data.get("reason") or "")[:300],
                "risk": str(result.data.get("risk")
                            or result.data.get("location_class") or "")[:60],
                "rule": str(result.data.get("policy_rule") or "")[:120]})
            _pending_save()
        out += (f"\n_(bekleyen onay: {len(_pending_tools)} — "
                "`/onay` onaylar)_")
    journal.append("system", f"Git checkpoint: {repo}",
                   data={"repo": repo, "ok": result.ok})
    return {"reply": f"💾 Checkpoint → `{repo}`\n{out}",
            "backend": "arac", "tool": result.to_dict()}
# ---------- politika ----------

def _journal_decision(action: Action, decision) -> None:
    journal.append("policy_decision", action.describe(), data={
        "action": action.type.value, "target": action.path or action.url or action.command,
        "decision": decision.to_dict(),
    })


ACTIVE_MODEL_FILE = DATA / "active_model.json"


def _get_active_id() -> str | None:
    try:
        return json.loads(ACTIVE_MODEL_FILE.read_text(encoding="utf-8")
                          ).get("model_id")
    except Exception:
        return None


def _set_active_id(model_id: str | None) -> None:
    if model_id is None:
        ACTIVE_MODEL_FILE.unlink(missing_ok=True)
        return
    ACTIVE_MODEL_FILE.write_text(json.dumps({"model_id": model_id}),
                                 encoding="utf-8")


def _find_model(query: str):
    """Serbest metin sorgusunu envanter kaydına eşler (id/ad/dosya adı).

    Karşılaştırma alfanümerik-normalize: 'qwen 3 14b' ≈ 'qwen3-14b'.
    """
    import re as _re
    from jarviscore.core.orchestrator import _fold
    q = _re.sub(r"[^a-z0-9]", "", _fold(query.strip()))
    if not q:
        return None
    best = None
    for rec in models.all():
        cands = {_fold(rec.id), _fold(rec.name),
                 _fold(Path(rec.path).stem if rec.path else "")}
        for c in cands:
            ca = _re.sub(r"[^a-z0-9]", "", c)
            if not ca:
                continue
            if q == ca or q in ca or (len(ca) >= 3 and ca in q):
                score = (2 if q == ca else 1) + (1 if rec.enabled else 0)
                if best is None or score > best[0]:
                    best = (score, rec)
    return best[1] if best else None


def _active_model(prefer_chat: bool = False, model_id: str | None = None):
    """Etkinleştirilmiş modeli döndürür (ModelRecord|None).

    Öncelik: 1) açık istek (model_id) 2) kalıcı seçili model
    (active_model.json — kullanıcı `/model` ile belirledi) 3) profil
    seçimli ilk uygun model. 'derin' profiller günlük sohbette atlanır.
    """
    mid = model_id or _get_active_id()
    if mid:
        rec = models.get(mid)
        if rec is not None and rec.enabled:
            return rec
    enabled = models.all(enabled_only=True)
    gguf = [r for r in enabled
            if r.backend == "gguf" and r.path.lower().endswith(".gguf")]
    if prefer_chat and gguf:
        light = [r for r in gguf if r.profile != "derin"]
        if light:
            gguf = light
    if gguf:
        return gguf[0]
    for rec in enabled:
        if rec.backend == "ollama" and rec.runtime_ref.startswith("ollama://"):
            return rec
    return None


def _vision_args(model_path: str) -> list[str]:
    """Modelin yanında mmproj*.gguf varsa --mmproj argümanını döndürür.

    Qwen3-VL / Gemma-3 gibi multimodal GGUF'lerde projector dosyası
    ayrıdır. Aynı klasörde birden çok mmproj olabilir (örn. gemma +
    qwen); model dosya adıyla en çok token paylaşanı seçilir.
    """
    import re as _re
    d = Path(model_path).parent

    def _norm(s: str) -> str:
        return _re.sub(r"[^a-z0-9]", "", s.lower())

    model_norm = _norm(Path(model_path).stem)
    best, best_score = None, 0
    try:
        for p in sorted(d.glob("*.gguf")):
            if not p.name.lower().startswith("mmproj") or not p.is_file():
                continue
            toks = [t for t in _re.findall(r"[a-z0-9]+", p.stem.lower())
                    if t != "mmproj" and len(t) >= 3]
            score = sum(1 for t in toks if t in model_norm)
            if score > best_score:
                best, best_score = p, score
    except OSError:
        pass
    return ["--mmproj", str(best)] if best else []


def _model_fit_warning(rec) -> str | None:
    """Model dosyası RAM+VRAM'e sığmıyorsa uyarı metni; yoksa None."""
    size = getattr(rec, "size_bytes", 0) or 0
    if not size:
        return None
    hw = HardwareProbe.report()
    vram = (hw.get("gpu") or {}).get("vram_gb") or 0
    usable = ((hw.get("ram_gb") or 0) + vram) * 0.8 * 1e9
    if size > usable:
        return (f"Bu model ~{size / 1e9:.0f} GB — sistemin kullanılabilir "
                f"belleği (RAM {hw.get('ram_gb')} GB + VRAM {vram} GB, "
                f"~%80'i) yetmez. Yükleme başarısız olur veya sistemi "
                f"boğar. Daha küçük bir quant/model seçin.")
    return None


def _kv_args() -> list[str]:
    """KV cache quantization argümanları (ayar: models.kv_cache_quant)."""
    q = str(settings.get("models", "kv_cache_quant", "f16"))
    if q in ("q8_0", "q4_0", "q4_1", "iq4_nl"):
        return ["--cache-type-k", q, "--cache-type-v", q]
    return []


def _offload_args(model_path: str) -> list[str]:
    """VRAM offload politikası (ayar: models.gpu_offload).

    auto: model VRAM'in ~%80'ine sığmıyorsa ve MoE ise uzman
    ağırlıklarını CPU'ya al (--cpu-moe) — dikkat/embedding GPU'da
    kalır, VRAM dramatik rahatlar, hız kaybı sınırlı.
    all: her zaman -ngl ile (ayar). cpu_moe: MoE'de her zaman CPU.
    """
    mode = str(settings.get("models", "gpu_offload", "auto"))
    if mode == "all":
        return []
    try:
        moe = LlamaCppServer._gguf_is_moe(str(model_path))
    except Exception:
        moe = False
    if not moe:
        return []
    if mode == "cpu_moe":
        return ["--cpu-moe"]
    # auto — yalnızca VRAM'e sığmayacaksa devreye gir
    size = LlamaCppServer._gguf_size_bytes(str(model_path))
    free = getattr(llm, "_free_vram_mb", lambda: None)()
    if free is not None and size / 1e6 > free * 0.8:
        return ["--cpu-moe"]
    return []


def _load_args(model_path: str,
               ctx_override: int | None = None) -> dict:
    """Modeli yüklemek için (ngl, extra_args) demeti — Model Yöneticisi.

    models.auto_offload açıksa plan_model'in kararını kullanır:
    sığarsa -ngl -1, MoE ise --cpu-moe, dense ise hesaplanan katman
    sayısı. Kapalıysa kullanıcının n_gpu_layers ayarı + eski
    gpu_offload modu geçerli olur.

    ctx_override: model kaydındaki ctx_size (>0) global ayarın
    yerine geçer — KV'si şişkin mimariler (Inkling) için.
    """
    from jarviscore.core.model_manager import plan_model
    ctx = int(ctx_override or settings.get("models", "ctx_size", 8192))
    vision = _vision_args(model_path)
    kv = _kv_args()
    if not settings.get("models", "auto_offload", True):
        return {"n_gpu_layers": int(settings.get("models",
                                                 "n_gpu_layers", -1)),
                "ctx_size": ctx,
                "extra_args": kv + _offload_args(model_path) + vision}
    mode = str(settings.get("models", "gpu_offload", "auto"))
    if mode == "all":
        return {"n_gpu_layers": -1, "ctx_size": ctx,
                "extra_args": kv + vision}
    if mode == "cpu_moe":
        moe = LlamaCppServer._gguf_is_moe(str(model_path))
        return {"n_gpu_layers": -1, "ctx_size": ctx,
                "extra_args": kv + (["--cpu-moe"] if moe else []) + vision}
    plan = plan_model(model_path, ctx_size=ctx)
    ngl = plan.get("ngl")
    off = ["--cpu-moe"] if plan.get("cpu_moe") else []
    return {"n_gpu_layers": (-1 if ngl is None else int(ngl)),
            "ctx_size": ctx,
            "extra_args": kv + off + vision, "plan": plan}


def _ctx_fit_warning(rec, ctx_size: int) -> str | None:
    """Bağlam boyutu KV cache'i boş RAM'e sığmıyorsa uyarı metni."""
    try:
        kv = LlamaCppServer._gguf_kv_bytes(str(rec.path), ctx_size)
    except Exception:
        return None
    free = LlamaCppServer._free_ram_mb()
    if free and kv / 1e6 > free * 0.9:
        return (f"ctx={ctx_size} için tahmini KV ~{kv / 1e9:.1f} GB — "
                f"boş RAM {free / 1024:.1f} GB; büyük ihtimalle yetmez. "
                f"Daha düşük ctx seçin veya KV quantization "
                f"(q8_0) açın.")
    return None


def _switch_model(query: str) -> dict:
    """Modeli aktif seçer: etkinleştirir + active_model.json'a yazar."""
    query = (query or "").strip()
    if not query:
        return {"reply": "Hangi model? `/modeller` ile listeleyebilirsiniz.",
                "backend": "orchestrator"}
    rec = _find_model(query)
    if rec is None:
        return {"reply": f"'{query}' ile eşleşen model bulunamadı. "
                "`/modeller` ile envanteri görün.", "backend": "orchestrator"}
    action = Action(type=ActionType.MODEL_MANAGE,
                    detail=f"activate {rec.id}", approved=True)
    decision = engine.evaluate(action)
    if not decision.allowed:
        _journal_decision(action, decision)
        return {"reply": f"Politika reddetti: {decision.reason}",
                "backend": "orchestrator"}
    if not rec.enabled:
        models.set_enabled(rec.id, True)
    _set_active_id(rec.id)
    journal.append("model", f"Aktif model değiştirildi: {rec.name}",
                   data={"model_id": rec.id, "profile": rec.profile,
                         "backend": rec.backend})
    warn = _model_fit_warning(rec)
    warn_txt = f"\n\n⚠ {warn}" if warn else ""
    return {"reply": (f"✅ Aktif model: **{rec.name}** "
                      f"(profil: {rec.profile}, backend: {rec.backend})\n"
                      "Sohbet bu modelle devam edecek; ilk mesajda "
                      "belleğe yüklenecek (~birkaç dakika sürebilir)."
                      + warn_txt),
            "backend": "orchestrator", "model_id": rec.id}


_RECALL_TRIGGERS = re.compile(
    r"(?i)(ne\s+yapt|neler\s+oldu|ne\s+oldu|yap[ıi]ld[ıi]|"
    r"değiştir|degistir|"
    r"olanlar|özet|ozet|aktivite|"
    r"durum|gelişme|gelisme|haber|neler\s+yapt|kayıt|kayit)")


def _temporal_recall(message: str) -> dict | None:
    """'dün ne yaptın?', 'bu hafta neler oldu?' gibi zamansal
    soruları journal'dan model çağırmadan cevaplar."""
    low = message.lower()
    if not _RECALL_TRIGGERS.search(low):
        return None
    now = time.time()
    day_start = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    # windows: (start_ts, end_ts, label)
    windows = [
        (day_start, now, "bugün"),
        (day_start - 86400, day_start, "dün"),
        (now - 7 * 86400, now, "son 7 gün"),
        (now - 14 * 86400, now - 7 * 86400, "geçen hafta"),
        (now - 30 * 86400, now, "son 30 gün"),
        (now - 60 * 86400, now - 30 * 86400, "geçen ay"),
    ]
    # hangi pencere(ler)?
    picked = []
    if re.search(r"(?i)\bbug[uü]n\b|\bbu\s+gun\b", low):
        picked.append(windows[0])
    if re.search(r"(?i)\bd[uü]n\b", low):
        picked.append(windows[1])
    if re.search(r"(?i)ge[cç]en\s+hafta", low):
        picked.append(windows[3])
    if re.search(r"(?i)bu\s+hafta", low):
        picked.append(windows[2])
    if re.search(r"(?i)ge[cç]en\s+ay", low):
        picked.append(windows[5])
    if re.search(r"(?i)bu\s+ay", low):
        picked.append(windows[4])
    if not picked:
        return None

    entries = journal.tail(50000)
    lines = []
    for start, end, label in picked:
        ev = [e for e in entries
              if start <= e.get("ts", 0) <= end]
        chats = sum(1 for e in ev if e.get("kind") == "chat")
        changes = sum(1 for e in ev if e.get("kind") == "file_change")
        decisions = sum(1 for e in ev if e.get("kind") == "policy_decision")
        media = sum(1 for e in ev if e.get("kind") == "media")
        models_ev = sum(1 for e in ev if e.get("kind") == "model")
        reminders = sum(1 for e in ev if e.get("kind") == "reminder")
        lines.append(f"## {label.capitalize()} — kayıtlar")
        lines.append("")
        lines.append(f"- 💬 Sohbet: **{chats}** · 📝 Dosya: **{changes}**"
                     f" · 🛡 Karar: **{decisions}** · 🎬 Medya: **{media}**"
                     + (f" · 🤖 Model: {models_ev}" if models_ev else "")
                     + (f" · ⏰ Hatırlatma: {reminders}"
                        if reminders else ""))
        recent = [e for e in ev if e.get("summary")][-10:]
        if recent:
            lines.append("")
            lines.append("**Son işlemler:**")
            for e in recent:
                when = time.strftime("%H:%M" if label in ("bugün", "dün")
                                     else "%d.%m %H:%M",
                                     time.localtime(e["ts"]))
                lines.append(f"- `{when}` {e['summary'][:110]}")
        lines.append("")
    journal.append("system", f"Zamansal hatırlama: {message[:80]}")
    return {"reply": "\n".join(lines).strip(),
            "backend": "orchestrator"}


def _proactive_items() -> list[dict]:
    """Yapılandırılmış proaktif satırlar — UI aksiyonları için
    'action' alanı taşır (brief/pending/resume)."""
    items: list[dict] = []
    today = date.today()
    # 1) Takvim: bugünkü program
    try:
        prog = []
        for r in reminders.list(enabled_only=True):
            try:
                nf = reminders.next_fire(r)
            except Exception:
                nf = None
            if nf and nf.date() == today:
                label = ((r.get("schedule") or {}).get("label")
                         or r.get("text", ""))[:60]
                prog.append(f"{nf.strftime('%H:%M')} {label}")
        if prog:
            items.append({"text": "📅 Bugünkü program: "
                                   + "; ".join(prog[:8]),
                          "action": "brief"})
    except Exception:
        pass
    # 2) Özel gün
    try:
        sp = [e["name"] for e in reminders.special_days(today.year)
              if e.get("date") == today]
        if sp:
            items.append({"text": "🎌 Bugün özel gün: "
                                   + ", ".join(sp),
                          "action": "brief"})
    except Exception:
        pass
    # 3) Hava (şehir ayarlıysa)
    try:
        w = _weather_now()
        if w and not w.startswith("("):
            # "Hava:" öneki şart — brifing kartı /hava/i ile eşliyor,
            # çıplak "🌦 🌡15°C" metni hücreyi boş bırakıyordu.
            items.append({"text": "🌦 Hava: " + w[:120],
                          "action": "brief"})
    except Exception:
        pass
    # 4) Bekleyen onaylar
    try:
        n = len(_pending_tools)
        if n:
            items.append({"text": f"🛡 {n} işlem onayınızı bekliyor "
                                  "— `/onay` veya `/reddet`",
                          "action": "pending"})
    except Exception:
        pass
    # 5) Yarım kalan checkpoint görevleri
    tasks = _unfinished_checkpoints(4)
    if tasks:
        items.append({"text": "⏸ Yarım kalan görevler: "
                              + " · ".join(tasks)
                              + " — 'devam et' ile sürdürülebilir",
                      "action": "resume"})
    return items


def _proactive_context() -> list[str]:
    """Faz 17 — tek taramada toplanan proaktif bağlam satırları.

    Takvim (bugünkü program + özel gün) + hava + bekleyen onaylar +
    yarım kalan checkpoint görevleri. Brifing ve /api/proactive
    tarafından kullanılır; tüm kaynaklar bağımsız try/except'te.
    """
    return [i["text"] for i in _proactive_items()]


def _unfinished_checkpoints(limit: int = 4) -> list[str]:
    """Konuşma arşivindeki checkpoint meta'larından yarım görevleri
    toplar (yeniden eskiye, tekil)."""
    tasks: list[str] = []
    seen: set[str] = set()
    try:
        for c in reversed(conversations.all_raw()):
            for m in reversed((c.get("messages") or [])[-30:]):
                ck = (m.get("meta") or {}).get("checkpoint")
                if ck:
                    t = str(ck)[:80]
                    if t not in seen:
                        seen.add(t)
                        tasks.append(t)
                    break
            if len(tasks) >= limit:
                break
    except Exception:
        pass
    return tasks


def _brief_reply() -> dict:
    """Son 24 saatin özeti — günlük brifing (proaktif bağlam +
    sohbet sayısı, dosya değişiklikleri, politika kararları,
    medya işleri, hatalar)."""
    day_ago = time.time() - 86400
    entries = [e for e in journal.tail(3000) if e.get("ts", 0) > day_ago]
    chats = [e for e in entries if e.get("kind") == "chat"]
    changes = [e for e in entries if e.get("kind") == "file_change"]
    decisions = [e for e in entries if e.get("kind") == "policy_decision"]
    approvals = [e for e in entries if e.get("kind") == "approval"]
    models_ev = [e for e in entries if e.get("kind") == "model"]
    errors = [e for e in entries
              if "hata" in str(e.get("summary", "")).lower()
              or "başarısız" in str(e.get("summary", "")).lower()
              or "reddedildi" in str(e.get("summary", "")).lower()]

    lines = ["## 📋 Brifing", ""]
    pro = _proactive_context()
    if pro:
        lines += pro + [""]
    lines += ["### Son 24 saat", ""]
    lines.append(f"- 💬 Sohbet: **{len(chats)}** mesaj")
    lines.append(f"- 📝 Dosya değişikliği: **{len(changes)}**")
    lines.append(f"- 🛡 Politika kararı: **{len(decisions)}**"
                 + (f" · onay: {len(approvals)}" if approvals else ""))
    if models_ev:
        lines.append(f"- 🤖 Model olayları: {len(models_ev)}")
    if errors:
        lines.append(f"- ⚠ Dikkat çeken: {len(errors)}")

    if changes:
        lines += ["", "**Son dosya işlemleri:**"]
        for e in changes[-8:]:
            when = time.strftime("%H:%M", time.localtime(e["ts"]))
            lines.append(f"- `{when}` {e.get('summary', '')[:100]}")
    if errors:
        lines += ["", "**Dikkat gerektirenler:**"]
        for e in errors[-5:]:
            when = time.strftime("%H:%M", time.localtime(e["ts"]))
            lines.append(f"- `{when}` {e.get('summary', '')[:100]}")
    # Opt-in model yorumu: deterministik olguları modele yorumlatır.
    # Model yeni bilgi ÜRETEMEZ — sadece verilen metni 2-3 cümleyle
    # özetler; her türlü hatada sessizce deterministik brifing döner.
    if settings.get("chat", "brief_llm", False):
        try:
            st = llm.status()
            if st.get("reachable"):
                facts = "\n".join(lines)
                r = llm.chat([
                    {"role": "system", "content":
                     "Sen bir brifing yorumcususun. Sana verilen "
                     "gerçekleri 2-3 kısa Türkçe cümleyle yorumla. "
                     "Yeni bilgi, sayı veya iddia EKLEME; sadece "
                     "verilenleri yorumla. Liste/kod kullanma."},
                    {"role": "user", "content": facts}])
                note = str(r.get("reply", "")).strip() \
                    if r.get("ok") else ""
                if note and len(note) < 800 \
                        and not note.startswith("Model hatası"):
                    lines += ["", "💬 **Model yorumu:**", "",
                              note]
        except Exception:
            pass

    journal.append("system", "Günlük brifing istendi (/ozet)")
    return {"reply": "\n".join(lines), "backend": "orchestrator"}


def _report_reply(days: int = 7) -> dict:
    """`/rapor [gün]` — son N günün markdown aktivite raporu.

    data/reports/ altına dosya olarak da yazılır.
    """
    days = max(1, min(days, 90))
    since = time.time() - days * 86400
    entries = [e for e in journal.tail(60000) if e.get("ts", 0) > since]
    kinds: dict[str, int] = {}
    for e in entries:
        k = e.get("kind", "?")
        kinds[k] = kinds.get(k, 0) + 1

    # proje bazlı aktivite (journal data.project_id varsa)
    per_project: dict[str, int] = {}
    for e in entries:
        pid = (e.get("data") or {}).get("project_id")
        if pid:
            per_project[pid] = per_project.get(pid, 0) + 1
    proj_names = {p["id"]: p["name"] for p in workspaces.list_projects()}

    # aktif günler (en az 1 kayıt olan günler)
    day_counts: dict[str, int] = {}
    for e in entries:
        d = time.strftime("%Y-%m-%d", time.localtime(e["ts"]))
        day_counts[d] = day_counts.get(d, 0) + 1

    # test istatistikleri
    ts = _test_stats()
    # persona öğrenmeleri
    p_counts = {"jarvis": len(persona.entries("jarvis")),
                "user": len(persona.entries("user")),
                "world": len(persona.entries("world"))}

    since_lbl = time.strftime("%d.%m.%Y",
                              time.localtime(since))
    lines = [f"# 📊 JarvisCore Aktivite Raporu — son {days} gün",
             f"_({since_lbl} → {time.strftime('%d.%m.%Y')})_", ""]
    lines.append("## Özet")
    lines.append("")
    for k in ("chat", "file_change", "policy_decision", "approval",
              "tool", "media", "model", "reminder", "system"):
        if kinds.get(k):
            lines.append(f"- **{k}**: {kinds[k]}")
    lines.append(f"- **Toplam kayıt**: {len(entries)}")
    if day_counts:
        busiest = max(day_counts.items(), key=lambda x: x[1])
        lines.append(f"- **En yoğun gün**: {busiest[0]} ({busiest[1]} kayıt)")
        lines.append(f"- **Aktif gün sayısı**: {len(day_counts)}")
    if ts.get("runs"):
        lines.append(f"- **Testler**: {ts['passed']}/{ts['total']} geçti "
                     f"({ts['failed']} hata, {ts['runs']} koşu)")
    lines.append(f"- **Öğrenilenler**: {sum(p_counts.values())} "
                 f"(jarvis {p_counts['jarvis']} · sen {p_counts['user']} "
                 f"· dünya {p_counts['world']})")

    if per_project:
        lines += ["", "## Proje bazlı aktivite"]
        for pid, n in sorted(per_project.items(),
                             key=lambda x: -x[1])[:10]:
            lines.append(f"- **{proj_names.get(pid, pid[:8])}**: {n} kayıt")

    # günlük dağılım (son 14 gün)
    lines += ["", "## Günlük aktivite"]
    for d in sorted(day_counts)[-14:]:
        bar = "█" * min(20, day_counts[d] // 5)
        lines.append(f"- `{d}` {day_counts[d]:4d} {bar}")

    # hatalar
    errors = [e for e in entries
              if "hata" in str(e.get("summary", "")).lower()
              or "başarısız" in str(e.get("summary", "")).lower()
              or "reddedildi" in str(e.get("summary", "")).lower()]
    if errors:
        lines += ["", "## ⚠ Dikkat çeken olaylar"]
        for e in errors[-10:]:
            when = time.strftime("%d.%m %H:%M",
                                 time.localtime(e["ts"]))
            lines.append(f"- `{when}` {e.get('summary', '')[:100]}")

    report = "\n".join(lines)
    out_dir = DATA / "reports"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"rapor-{time.strftime('%Y-%m-%d')}.md"
    out_path.write_text(report, encoding="utf-8")
    journal.append("system", f"Rapor üretildi: {out_path.name}",
                   data={"days": days, "entries": len(entries)})
    return {"reply": report + f"\n\n📄 Kaydedildi: `{out_path}`",
            "backend": "orchestrator"}


def _model_status_reply() -> dict:
    """llama-server + aktif model durumunu özetler."""
    st = llm.status()
    active = _active_model(prefer_chat=True)
    loaded = st.get("loaded_model")
    active_txt = active.name if active else "(seçilmedi)"
    if st.get("reachable") or st.get("running"):
        name = Path(loaded).name if loaded else "bilinmiyor"
        reply = (f"llama-server çalışıyor; bellekteki model: `{name}`\n"
                 f"Seçili aktif model: **{active_txt}**")
        if loaded and active and Path(loaded).name.lower() \
                != Path(active.path).name.lower():
            reply += ("\n_Not: bellektekiler farklı — ilk mesajda "
                      "seçili model yüklenir._")
    else:
        reply = ("llama-server şu an kapalı — model bellekte yüklü değil. "
                 f"Seçili aktif model: **{active_txt}**; ilk mesajınızda "
                 "otomatik yüklenir (~birkaç dakika sürebilir).")
    return {"reply": reply, "backend": "llama.cpp"}


def _tts_voice() -> str | None:
    return settings.get("media", "tts_voice") or None


def _stt_lang() -> str | None:
    v = settings.get("media", "stt_language", "auto")
    return None if v in (None, "", "auto") else v


_APPROVAL_KEYS = {
    "require_approval_run_command": ActionType.RUN_COMMAND,
    "require_approval_write": ActionType.WRITE_LOCAL,
    "require_approval_fetch": ActionType.NETWORK_READ,
    "require_approval_delete": ActionType.DELETE_LOCAL,
    "require_approval_social": ActionType.SOCIAL_POST,
}


def _set_autostart(enabled: bool) -> None:
    """Windows açılışında başlatma — HKCU Run anahtarı."""
    try:
        import winreg
        key_path = (r"Software\Microsoft\Windows\CurrentVersion\Run")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0,
                            winreg.KEY_SET_VALUE) as k:
            if enabled:
                cmd = (f'"{sys.executable}" -m uvicorn '
                       f'jarviscore.server.app:app --host 127.0.0.1 '
                       f'--port 8765')
                winreg.SetValueEx(k, "JarvisCore", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, "JarvisCore")
                except FileNotFoundError:
                    pass
    except Exception as e:
        journal.append("system", f"Autostart ayarı başarısız: {e}")


def _apply_settings(group: str, applied: dict) -> list[str]:
    """Değişen ayarları canlı bileşenlere uygular; restart notları döner."""
    notes: list[str] = []
    if group == "models":
        if "idle_unload_seconds" in applied:
            llm.idle_unload_seconds = int(applied["idle_unload_seconds"])
        for k in ("ctx_size", "n_gpu_layers", "auto_load_on_start"):
            if k in applied:
                notes.append(f"{k}: sonraki model yüklemesinde geçerli")
    elif group == "media":
        mv = settings.all().get("media", {})
        media.defaults = {k: mv.get(k) for k in
                          ("video_frames", "video_steps", "video_height",
                           "video_width", "video_guidance")}
        media.vram_min_mb = int(mv.get("vram_min_mb", 9216))
        media.ram_min_mb = int(mv.get("ram_min_mb", 12288))
        media.comfyui_configure(
            autostart=mv.get("comfyui_autostart", True),
            url=mv.get("comfyui_url"),
            port=mv.get("comfyui_port", 8188),
            extra_args=mv.get("comfyui_extra_args", ""))
    elif group == "policy":
        if "mode" in applied:
            try:
                engine.set_mode(_mode_enum(str(applied["mode"])))
            except ValueError:
                notes.append("Geçersiz mod değeri yok sayıldı")
        # Yalnızca kullanıcı gerçekten ayarladıysa override uygula —
        # varsayılanlar mevcut politika davranışını değiştirmesin.
        stored = settings.stored("policy")
        ov = {t: bool(stored[k]) for k, t in _APPROVAL_KEYS.items()
              if k in stored}
        # social_autonomy=otomatik → SOCIAL_POST onayı atlanır; ama
        # require_approval_social açıkça ayarlandıysa o kazanır.
        if (str(stored.get("social_autonomy") or "") == "otomatik"
                and ActionType.SOCIAL_POST not in ov):
            ov[ActionType.SOCIAL_POST] = False
        engine.set_approval_overrides(ov)
        from jarviscore.policy import locations
        locations.set_extra_protected(
            settings.get("policy", "critical_dirs", []) or [])
    elif group == "system":
        if "autostart" in applied:
            _set_autostart(bool(applied["autostart"]))
    elif group == "paths":
        notes.append("Yol değişiklikleri yeniden başlatmada geçerli")
    return notes


def _apply_all_settings() -> None:
    """Açılışta kayıtlı ayarları bileşenlere uygular."""
    for grp in SCHEMA_GROUPS:
        _apply_settings(grp, settings.all().get(grp, {}))


_COMFY_STARTUP_DONE = False


def startup_comfyui(*, background: bool = True) -> bool:
    """Tek seferlik ComfyUI başlatma kısayolu (gerçek sunucu girişi).

    Süreç başına yalnızca bir kez çalışır; import sırasında çağrılmaz.
    FastAPI startup olayı bunu kullanır. pytest altında veya
    JARVIS_SKIP_COMFY_START=1 iken hiçbir alt süreç oluşturmaz.
    """
    global _COMFY_STARTUP_DONE
    if _COMFY_STARTUP_DONE:
        return False
    _COMFY_STARTUP_DONE = True
    if (os.environ.get("JARVIS_SKIP_COMFY_START") == "1"
            or "pytest" in sys.modules):
        return False

    def _go() -> None:
        try:
            media.comfyui_ensure_started()
        except Exception as e:  # noqa: BLE001 — açılış engellenmemeli
            journal.append("system", f"ComfyUI otomatik başlatma hatası: {e}")

    if background:
        threading.Thread(target=_go, daemon=True,
                         name="comfyui-autostart").start()
    else:
        _go()
    return True


@app.on_event("startup")
def _on_startup_comfyui() -> None:
    """Uvicorn/desktop gerçek açılışında ComfyUI'yi hazırla (non-blocking)."""
    startup_comfyui()


def _list_models_reply() -> dict:
    rows = []
    for r in models.all():
        gb = f"{r.size_bytes/1e9:.1f} GB" if r.size_bytes else "?"
        flag = "✅" if _get_active_id() == r.id else ("●" if r.enabled else "○")
        rows.append(f"{flag} `{r.id}` — {r.name} · {r.profile} · "
                    f"{r.backend} · {gb}")
    scanned = models.scan_roots(MODEL_ROOTS)
    for s in scanned:
        if not any(r.path == s.path for r in models.all()):
            gb = f"{s.size_bytes/1e9:.1f} GB" if s.size_bytes else "?"
            rows.append(f"◇ `{s.id}` — {s.name} · tarandı · {gb}")
    body = "\n".join(rows) if rows else "(envanter boş)"
    return {"reply": f"**Model envanteri**\n\n{body}\n\n"
            "Aktif seçmek için: `/model <ad>` veya 'aktif modeli X yap'",
            "backend": "orchestrator"}


def _ollama_model_name(rec) -> str:
    return rec.runtime_ref[len("ollama://"):]


# ---------- hatırlatıcılar / bildirimler / onay ----------

# ---------- hatırlatmalar + bildirimler routes/reminders.py'de ----------
from jarviscore.server.routes import reminders as _rem_routes  # noqa: E402
app.include_router(_rem_routes.router)


# ---------- sistem endpoint'leri routes/system.py'de ----------
from jarviscore.server.routes import system as _sys_routes  # noqa: E402
app.include_router(_sys_routes.router)

# ---------- bot/admin endpoint'leri routes/{bots,admin}'de ----------
from jarviscore.server.routes import bots as _bots_routes  # noqa: E402
from jarviscore.server.routes import admin as _admin_routes  # noqa: E402
from jarviscore.server.routes import context as _ctx_routes  # noqa: E402
from jarviscore.server.routes import agentruns as _ar_routes  # noqa: E402
from jarviscore.server.routes import releases as _rel_routes  # noqa: E402
from jarviscore.server.routes import intentsuggest as _is_routes  # noqa: E402
from jarviscore.server.routes import onboarding as _onb_routes  # noqa: E402
app.include_router(_bots_routes.router)
app.include_router(_admin_routes.router)
app.include_router(_ctx_routes.router)
app.include_router(_ar_routes.router)
app.include_router(_rel_routes.router)
app.include_router(_is_routes.router)
app.include_router(_onb_routes.router)

# ---------- proje/arsiv/karantina routes/{projects,archive,quarantine}'da ----------
from jarviscore.server.routes import projects as _proj_routes  # noqa: E402
from jarviscore.server.routes import archive as _arch_routes  # noqa: E402
from jarviscore.server.routes import quarantine as _quar_routes  # noqa: E402
app.include_router(_proj_routes.router)
app.include_router(_arch_routes.router)
app.include_router(_quar_routes.router)
# chat/_impl.py _create_project'i _srv uzerinden bekler (modul tasinirken
# app.py'den routes/projects'e tasinmisti) — geriye donuk alias.
_create_project = _proj_routes._create_project

# ---------- MCP + skill'ler routes/{mcp,skills}'de ----------
from jarviscore.server.routes import mcp as _mcp_routes  # noqa: E402
from jarviscore.server.routes import skills as _skills_routes  # noqa: E402
app.include_router(_mcp_routes.router)
app.include_router(_skills_routes.router)

# ---------- modeller routes/models'de ----------
from jarviscore.server.routes import models as _models_routes  # noqa: E402
app.include_router(_models_routes.router)

# ---------- medya routes/media'da ----------
from jarviscore.server.routes import media as _media_routes  # noqa: E402
app.include_router(_media_routes.router)

# ---------- sosyal medya routes/social'da ----------
from jarviscore.server.routes import social as _social_routes  # noqa: E402
app.include_router(_social_routes.router)

# ---------- hesap bağlantıları routes/connections'da ----------
from jarviscore.server.routes import connections as _conn_routes  # noqa: E402
app.include_router(_conn_routes.router)
# sohbet akışı video kare çıkarımını kullanır — routes/media'dan geri al
from jarviscore.server.routes.media import (  # noqa: E402
    _extract_video_frames, _video_intent_path)

# ---------- arac kesfi/gorev routes/{customtools,discovery,tasks}'de ----------
from jarviscore.server.routes import customtools as _ct_routes  # noqa: E402
from jarviscore.server.routes import discovery as _disc_routes  # noqa: E402
from jarviscore.server.routes import tasks as _tasks_routes  # noqa: E402
app.include_router(_ct_routes.router)
app.include_router(_disc_routes.router)
app.include_router(_tasks_routes.router)

# ---------- arac cagrisi routes/tools'da ----------
from jarviscore.server.routes import tools as _tools_routes  # noqa: E402
app.include_router(_tools_routes.router)

# ---------- onay endpoint'leri routes/approvals'da ----------
from jarviscore.server.routes import approvals as _appr_routes  # noqa: E402
app.include_router(_appr_routes.router)

# ---------- arayuz endpoint'leri routes/ui'da ----------
from jarviscore.server.routes import ui as _ui_routes  # noqa: E402
app.include_router(_ui_routes.router)


# ---------- bildirimler routes/reminders.py'de ----------
# Sesli anons tekrar koruması — aynı metin 10 dk'da bir, aynı etiket
# (reminder/brief/say) 60 sn'de bir çalınır. Tekrarlayan hatırlatma
# spam'ini keser; journal'a "atlandı" düşer.
_VOICE_RECENT: dict[str, float] = {}
_VOICE_SAME_TEXT_S = 600.0
_VOICE_TAG_GAP_S = 60.0


def _voice_say(text: str, tag: str = "say") -> None:
    """Metni Piper TTS ile seslendirip arka planda oynatır."""
    try:
        short = re.sub(r"[#*`\[\]]", "", text)[:600]
        now = time.time()
        import hashlib
        sig = f"{tag}:{hashlib.md5(short.encode('utf-8', 'ignore')).hexdigest()}"
        if now - _VOICE_RECENT.get(sig, 0.0) < _VOICE_SAME_TEXT_S:
            journal.append("media", f"Sesli {tag} atlandı (aynı metin)",
                           data={"tag": tag, "text": short[:80]})
            return
        gsig = f"__tag__{tag}"
        if now - _VOICE_RECENT.get(gsig, 0.0) < _VOICE_TAG_GAP_S:
            journal.append("media", f"Sesli {tag} atlandı (sık)",
                           data={"tag": tag, "text": short[:80]})
            return
        _VOICE_RECENT[sig] = now
        _VOICE_RECENT[gsig] = now
        # İstek anında journal'a düş — sesin kaynağını her zaman izlenebilir
        # kılar (geçmişte ses çalınıp journal'da iz yoktu). PID + arayan
        # fonksiyon eklendi: zombi süreç şüphesinde ayırt edici.
        try:
            import inspect
            caller = inspect.currentframe().f_back
            caller_name = (caller.f_code.co_name if caller else "?")
        except Exception:
            caller_name = "?"
        journal.append("media", f"Sesli {tag} istendi",
                       data={"tag": tag, "text": short[:120],
                             "pid": os.getpid(), "caller": caller_name})
        out = str(Path(r"E:\JarvisCoreModels\out")
                  / f"{tag}_{int(time.time())}.wav")
        res = media.synthesize(short, out_path=out, voice=_tts_voice())
        if res.get("ok") and Path(out).exists():
            subprocess.Popen(
                ["powershell", "-NoProfile", "-Command",
                 f"(New-Object Media.SoundPlayer '{out}').PlaySync()"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            journal.append("media", f"Sesli {tag} oynatıldı",
                           data={"path": out})
    except Exception:
        pass


def _voice_brief(text: str) -> None:
    """Brifingi Piper TTS ile seslendirip arka planda oynatır."""
    _voice_say(text, "brief")


def _reminder_sound(rem: dict) -> None:
    """Hatırlatma için anında bip + (ayar açıksa) sesli anons.

    Seslendirme arka plan thread'inde: TTS sentezi saniyeler sürebilir,
    scheduler döngüsünü bloklamamalı.
    """
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:
        pass
    try:
        if not settings.get("ui", "reminder_voice", True):
            return
    except Exception:
        return
    text = f"Hatırlatma: {rem.get('text', '')[:200]}"
    threading.Thread(target=_voice_say, args=(text, "reminder"),
                     daemon=True).start()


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


def _fire_video_action(rem: dict, sched: dict) -> None:
    """Zamanlanmış video üretimi — arka planda başlatır."""
    prompt = sched.get("prompt") or rem["text"]
    gate = _gpu_busy_reply()
    if gate:
        reminders.notify("🎬 Zamanlanmış video",
                         gate["reply"], kind="media")
        return
    def _go():
        try:
            res = media.generate_video(prompt)
            jid = res.get("job_id", "?")
            ok = res.get("ok", False)
            reminders.notify(
                "🎬 Zamanlanmış video",
                (f"Video işi başlatıldı: {jid}" if ok
                 else f"Video başlatılamadı: {res.get('error', '?')}"),
                kind="media")
            _notify.toast("JarvisCore",
                          f"Zamanlanmış video: {jid}" if ok
                          else f"Video hatası: {res.get('error','?')}")
            journal.append("media",
                           f"Zamanlanmış video: {prompt[:80]}",
                           data={"job_id": jid, "ok": ok})
        except Exception as e:
            reminders.notify("🎬 Zamanlanmış video",
                             f"Hata: {e}", kind="media")
    threading.Thread(target=_go, daemon=True).start()


def _chain_body() -> str:
    """Zincir brifingi gövdesi — 7 günlük aktivite + proje sağlığı +
    bekleyen hatırlatmalar + bugün özel gün mü."""
    week_ago = time.time() - 7 * 86400
    entries = [e for e in journal.tail(30000) if e.get("ts", 0) > week_ago]
    kinds: dict[str, int] = {}
    for e in entries:
        k = e.get("kind", "?")
        kinds[k] = kinds.get(k, 0) + 1

    lines = ["## 📊 Haftalık zincir brifingi", ""]
    lines.append("**Aktivite (7 gün):** " +
                 " · ".join(f"{k}: {v}" for k, v in
                           sorted(kinds.items(), key=lambda x: -x[1])[:8]))

    # Proje sağlığı
    try:
        health = _projects_health()
        names = {p["id"]: p["name"] for p in workspaces.list_projects()}
        scored = sorted(health.items(),
                        key=lambda kv: kv[1]["score"])
        if scored:
            lines += ["", "**Proje sağlığı:**"]
            for pid, h in scored[:3]:   # en düşük 3
                lines.append(f"- ⚠ {names.get(pid, pid)}: "
                             f"{h['score']}/100 ({h['level']})")
            best = scored[-1]
            lines.append(f"- 🏆 En iyi: {names.get(best[0], best[0])} "
                         f"{best[1]['score']}/100")
    except Exception:
        pass

    # Bekleyen hatırlatmalar
    try:
        pending = [r for r in reminders.list()
                   if r.get("enabled", True)]
        if pending:
            lines += ["", f"**Hatırlatmalar:** {len(pending)} aktif"]
            for r in pending[:5]:
                nf = reminders.next_fire(r)
                when = (nf.strftime("%d.%m %H:%M") if nf else "—")
                lines.append(f"- {r.get('text','')[:60]} → {when}")
    except Exception:
        pass

    # Bugün özel gün mü
    try:
        today = date.today()
        for d in special_days(today.year):
            if d["date"] == today:
                lines += ["", f"🌙 **{d['name']}** — hayırlı olsunlar."]
                break
    except Exception:
        pass

    journal.append("system", "Zincir brifingi ateşlendi")
    return "\n".join(lines)


def _fire_chain_action(rem: dict, sched: dict) -> None:
    """Çok adımlı brifing — tek bildirimde birleşik rapor."""
    try:
        body = _chain_body()
    except Exception:
        body = rem["text"]
    reminders.notify("📊 Haftalık zincir brifingi", body[:1500],
                     kind="reminder")
    _notify.toast("JarvisCore", "Haftalık brifing hazır")
    journal.append("reminder",
                   f"Zincir brifingi ateşlendi: {rem['text'][:80]}",
                   data={"reminder_id": rem["id"]})


def _fire_agent_action(rem: dict, sched: dict) -> None:
    """Zamanlanmış ajan görevi — metin chat akışından geçirilir,
    sonuç bildirim + toast olarak düşer. Model yüklü değilse kural
    tabanlı yanıt gelir; hata yutulmaz, bildirime yazılır."""
    prompt = sched.get("prompt") or rem["text"]

    def _go():
        try:
            _body = ChatIn(message=f"[Zamanlanmış görev] {prompt}")
            res = _persist_chat(_body, _chat_impl(_body))
            reply = (res.get("reply") or "(boş yanıt)")[:800]
            reminders.notify("🤖 Zamanlanmış ajan", reply, kind="agent")
            _notify.toast("JarvisCore", "Zamanlanmış görev tamamlandı")
            journal.append("reminder",
                           f"Ajan görevi ateşlendi: {prompt[:80]}",
                           data={"reminder_id": rem["id"], "ok": True})
        except Exception as e:
            reminders.notify("🤖 Zamanlanmış ajan", f"Hata: {e}",
                             kind="agent")
            journal.append("reminder",
                           f"Ajan görevi hatası: {prompt[:80]} — {e}",
                           data={"reminder_id": rem["id"], "ok": False})
    threading.Thread(target=_go, daemon=True, name="agent-task").start()


def _fire_content_action(rem: dict, sched: dict) -> None:
    """Zamanlanmış içerik üretimi — İçerik Hattı çalışır; politika
    onay gerektiriyorsa taslaklar onay kuyruğuna düşer, gerektirmiyorsa
    doğrudan paylaşılır."""
    topic = str(sched.get("topic") or rem.get("text") or "")
    plats = sched.get("platforms") or ["instagram"]
    with_image = bool(sched.get("with_image"))
    pipe = content_pipeline
    if pipe is None:
        reminders.notify("📰 Zamanlanmış içerik",
                         "İçerik hattı kullanılamıyor.", kind="social")
        return

    def _go():
        try:
            pack = pipe.produce(topic, plats, with_image=with_image)
            drafts = pack.get("drafts") or {}
            if not drafts:
                reminders.notify("📰 Zamanlanmış içerik",
                                 f"Taslak üretilemedi: {topic[:80]}",
                                 kind="social")
                return
            action = Action(type=ActionType.SOCIAL_POST,
                            detail=f"zamanlanmış içerik: {topic[:100]}")
            decision = engine.evaluate(action)
            _journal_decision(action, decision)
            if decision.allowed:
                results = pipe.publish(drafts, approved=True,
                                       draft_id=pack.get("draft_id"))
                ok = sum(1 for r in results.values() if r.ok)
                reminders.notify(
                    "📰 Zamanlanmış içerik",
                    f"{topic[:80]} — {ok}/{len(results)} platforma "
                    "paylaşıldı.", kind="social")
            elif decision.requires_approval:
                with _PENDING_LOCK:
                    _pending_tools.append({
                        "kind": "content_post", "topic": topic,
                        "drafts": drafts,
                        "draft_id": pack.get("draft_id"),
                        "image": pack.get("image"),
                        "_ts": time.time(),
                        "reason": "Zamanlanmış içerik paylaşımı "
                                  "onay gerektirir.",
                        "risk": "yüksek",
                        "rule": str(decision.matched_rule or "")[:120]})
                    _pending_save()
                reminders.notify(
                    "📰 Zamanlanmış içerik",
                    f"Taslaklar hazır: {topic[:80]} — onay bekliyor.",
                    kind="social")
            else:
                reminders.notify(
                    "📰 Zamanlanmış içerik",
                    f"Paylaşım engellendi: {decision.reason}",
                    kind="social")
            journal.append("social",
                           f"Zamanlanmış içerik işlendi: {topic[:80]}",
                           data={"topic": topic, "platforms": plats,
                                 "reminder_id": rem.get("id")})
        except Exception as e:  # noqa: BLE001
            reminders.notify("📰 Zamanlanmış içerik",
                             f"Hata: {e}", kind="social")
            journal.append("social",
                           f"Zamanlanmış içerik hatası: {e}",
                           data={"reminder_id": rem.get("id")})
    threading.Thread(target=_go, daemon=True,
                     name="content-task").start()


_WMO_TR = {0: "açık", 1: "çoğunlukla açık", 2: "parçalı bulutlu",
           3: "kapalı", 45: "sisli", 48: "kırağılı sis",
           51: "hafif çisenti", 53: "çisenti", 55: "yoğun çisenti",
           61: "hafif yağmurlu", 63: "yağmurlu", 65: "şiddetli yağmur",
           71: "hafif karlı", 73: "karlı", 75: "yoğun karlı",
           80: "hafif sağanak", 81: "sağanak", 82: "şiddetli sağanak",
           95: "gök gürültülü", 96: "dolu sağanaklı",
           99: "şiddetli dolu sağanaklı"}


def _research_query(message: str) -> str | None:
    """Faz 18 — 'araştır X' tarzı istekleri yakalar.

    Dönen değer konu metni (rapor/etiket için); None → normal sohbet.
    'incele' dosya bağlamında rule_intent tarafından zaten yakalanır,
    buraya ancak niyet belirsizse düşer.
    """
    import unicodedata
    low = "".join(c for c in unicodedata.normalize("NFKD", message.lower())
                  if not unicodedata.combining(c)).strip()
    low = low.replace("ı", "i")
    if low.startswith(("/arastir ", "/arastirma ", "/research ",
                       "/araştır ", "/araştırma ")):
        return low.split(None, 1)[-1][:120]
    # 'araştır' komut biçimi: "X'i araştır", "X hakkında araştır"
    if re.search(r"(arastir\w*|arastirma|literatur|kaynak ara|"
                 r"karsilastir|incele\b|hakkinda)", low):
        # soru/olgu kısaltmaları hariç — 'incele' tek başına dosya
        # niyeti olabilir ama o yol zaten rule_intent'te kesilir
        return message.strip()[:120]
    return None


_WEATHER_CACHE: dict = {"ts": 0.0, "text": ""}
_WEATHER_TTL = 1800  # 30 dk


def _weather_now() -> str:
    """Open-Meteo (anahtarsız) ile takvim.weather_city şehrinin
    güncel havasını Türkçe özetler. Sonuç 30 dk önbelleklenir —
    proaktif bağlam her sohbet turunda çağrılabilir."""
    import urllib.parse
    import urllib.request
    city = str(settings.get("takvim", "weather_city", "") or "").strip()
    if not city:
        return "(hava durumu için Ayarlar → Takvim → Şehir girin)"
    if time.time() - _WEATHER_CACHE["ts"] < _WEATHER_TTL \
            and _WEATHER_CACHE.get("city") == city:
        return _WEATHER_CACHE["text"]
    geo = "https://geocoding-api.open-meteo.com/v1/search?" + \
        urllib.parse.urlencode({"name": city, "count": 1,
                                "language": "tr", "format": "json"})
    with urllib.request.urlopen(geo, timeout=10) as r:
        g = json.loads(r.read())
    res = (g.get("results") or [])
    if not res:
        out = f"(şehir bulunamadı: {city})"
        _WEATHER_CACHE.update(ts=time.time(), text=out, city=city)
        return out
    lat, lon = res[0]["latitude"], res[0]["longitude"]
    fc = "https://api.open-meteo.com/v1/forecast?" + \
        urllib.parse.urlencode({"latitude": lat, "longitude": lon,
                                "current": "temperature_2m,"
                                "apparent_temperature,weather_code,"
                                "wind_speed_10m",
                                "timezone": "auto"})
    with urllib.request.urlopen(fc, timeout=10) as r:
        cur = json.loads(r.read()).get("current", {})
    desc = _WMO_TR.get(int(cur.get("weather_code", -1)), "bilinmiyor")
    out = (f"🌡 {cur.get('temperature_2m')}°C (hissedilen "
           f"{cur.get('apparent_temperature')}°C), {desc}, "
           f"rüzgar {cur.get('wind_speed_10m')} km/sa — {city}")
    _WEATHER_CACHE.update(ts=time.time(), text=out, city=city)
    return out


def _scan_watch_code_files(ev: dict) -> None:
    """Watchfolder'da yeni görülen kod dosyalarını karantina taramasından
    geçirir — bulgu varsa bildirim + journal (dosya OTOMATİK karantinaya
    ALINMAZ, sadece uyarılır; sessizce dosya taşımak veri kaybı riski)."""
    from jarviscore.core import quarantine as _quar_mod
    flagged = []
    for f in (ev.get("files") or [])[:10]:
        p = Path(f.get("path", ""))
        try:
            findings = _quar_mod._scan(p)
        except Exception:
            continue
        if findings:
            flagged.append((p.name, len(findings)))
    if not flagged:
        return
    names = ", ".join(f"{n} ({c} bulgu)" for n, c in flagged[:5])
    reminders.notify(
        "🛡 Watch: şüpheli kod deseni",
        f"{ev.get('path')}: {names} — karantinayı gözden geçirin.",
        kind="security")
    journal.append("security",
                   f"Watch taraması bulgu: {names} @ {ev.get('path')}",
                   data={"watch_id": ev.get("watch_id"),
                         "flagged": flagged})


def _fire_reminder(rem: dict) -> None:
    """Vadesi gelen hatırlatıcıyı ateşler: bildirim + toast + journal."""
    sched = rem.get("schedule") or {}
    if sched.get("action") == "agent":
        _fire_agent_action(rem, sched)
        reminders.mark_fired(rem["id"])
        return
    if sched.get("action") == "video":
        _fire_video_action(rem, sched)
        reminders.mark_fired(rem["id"])
        return
    if sched.get("action") == "chain":
        _fire_chain_action(rem, sched)
        reminders.mark_fired(rem["id"])
        return
    if sched.get("action") == "content":
        _fire_content_action(rem, sched)
        reminders.mark_fired(rem["id"])
        return
    if sched.get("weather"):
        try:
            w = _weather_now()
            body = (rem["text"] + "\n\n" + w) if w else rem["text"]
        except Exception:
            body = rem["text"]
        title = "🌦 " + (sched.get("label") or rem["text"][:60])
    elif sched.get("briefing") or sched.get("type") == "briefing":
        try:
            body = _brief_reply().get("reply", rem["text"])[:800]
            title = "☀️ Günlük Brifing"
        except Exception:
            body, title = rem["text"], "⏰ Hatırlatma"
        # sesli brifing — arka planda TTS + oynatma
        threading.Thread(target=_voice_brief, args=(body,),
                         daemon=True).start()
    else:
        label = sched.get("label") or rem["text"][:60]
        title = f"⏰ {label}"
        body = rem["text"]
    reminders.notify(title, body, kind="reminder")
    journal.append("reminder", f"Hatırlatma ateşlendi: {rem['text'][:100]}",
                   data={"reminder_id": rem["id"]})
    reminders.mark_fired(rem["id"])
    _reminder_sound(rem)


def _video_done_hook(job: dict) -> None:
    """Video işi bitince bildirim + toast (media.on_job_done)."""
    jid = job.get("id", "?")
    ok = job.get("status") == "done"
    out = job.get("out") or (job.get("result") or {}).get("out", "")
    if ok:
        reminders.notify("🎬 Video hazır",
                         f"İş {jid} tamamlandı. Çıktı: {out}",
                         kind="media")
    else:
        err = (job.get("result") or {}).get("error", "bilinmeyen")
        reminders.notify("🎬 Video başarısız",
                         f"İş {jid}: {err}", kind="media")
    journal.append("media", f"Video işi bitti ({job.get('status')}): {jid}",
                   data={"job_id": jid, "ok": ok})


media.on_job_done = _video_done_hook


def _reminder_loop() -> None:
    """30 sn'de bir vadesi gelen hatırlatıcıları + sıcak klasörleri tarar."""
    while True:
        try:
            for rem in reminders.due():
                _fire_reminder(rem)
        except Exception:
            pass
        try:
            for ev in _watchfolders.scan():
                names = ", ".join(Path(f["path"]).name
                                  for f in ev["files"][:5])
                more = f" +{ev['count'] - 5} daha" \
                    if ev["count"] > 5 else ""
                reminders.notify(
                    "📁 Sıcak klasör",
                    f"{ev['path']} içinde {ev['count']} değişiklik: "
                    f"{names}{more}", kind="watch")
                journal.append("system",
                               f"Watch folder: {ev['count']} dosya — "
                               f"{ev['path']}",
                               data={"watch_id": ev["watch_id"],
                                     "count": ev["count"]})
                _scan_watch_code_files(ev)
        except Exception:
            pass
        try:
            _loadwatch.update()
        except Exception:
            pass
        try:
            _eval_condition_rules()
        except Exception:
            pass
        try:
            _maybe_auto_backup()
        except Exception:
            pass
        try:
            _maybe_checkpoint_reminder()
        except Exception:
            pass
        try:
            _maybe_self_improve()
        except Exception:
            pass
        time.sleep(30)


_CONDITION_STATE: dict[str, bool] = {}


def _rule_metric_value(metric: str, snap: dict) -> float | None:
    """telemetry snapshot'tan kural metriğini çıkarır."""
    g = snap.get("gpu") or {}
    r = snap.get("ram") or {}
    m = {
        "gpu_util": g.get("gpu_util_pct"),
        "gpu_temp": g.get("gpu_temp_c"),
        "vram_used_gb": (g.get("vram_used_mb") or 0) / 1024
                        if g.get("vram_used_mb") is not None else None,
        "vram_used_pct": g.get("vram_used_pct"),
        "ram_used_pct": r.get("used_pct"),
        "ram_free_gb": r.get("free_gb"),
    }
    try:
        return float(m.get(metric)) if m.get(metric) is not None else None
    except (TypeError, ValueError):
        return None


def _eval_condition_rules() -> None:
    """Ayarlardaki koşul kurallarını telemetriye karşı değerlendirir.

    Her kural {metrik, op, deger, mesaj}; sadece false→true geçişinde
    bildirim gönderir (spam önleme).
    """
    rules = settings.get("kosullar", "rules", []) or []
    if not rules:
        _CONDITION_STATE.clear()
        return
    from jarviscore.core.telemetry import snapshot as _snap
    st = llm.status()
    snap = _snap(llm.base_url if st.get("reachable") else None, st)
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict):
            continue
        val = _rule_metric_value(str(rule.get("metrik") or ""), snap)
        if val is None:
            continue
        try:
            target = float(rule.get("deger"))
        except (TypeError, ValueError):
            continue
        op = str(rule.get("op") or ">")
        hit = {">": val > target, ">=": val >= target,
               "<": val < target, "<=": val <= target,
               "==": val == target}.get(op, val > target)
        key = f"{i}:{rule.get('metrik')}:{op}:{target}"
        was = _CONDITION_STATE.get(key, False)
        if hit and not was:
            msg = str(rule.get("mesaj") or
                      f"{rule.get('metrik')} {op} {target} (şu an {val:g})")
            reminders.notify("⚙️ Koşul", msg, kind="condition")
            journal.append("system", f"Condition: {msg}",
                           data={"rule": rule})
        _CONDITION_STATE[key] = hit


def _maybe_auto_backup() -> None:
    """system.backup_interval_days > 0 ise periyodik data/ yedeği."""
    days = int(settings.get("system", "backup_interval_days", 0) or 0)
    if days <= 0:
        return
    _backup_dir().mkdir(parents=True, exist_ok=True)
    zips = list(_backup_dir().glob("*.zip"))
    newest = max((f.stat().st_mtime for f in zips), default=0)
    if time.time() - newest < days * 86400:
        return
    res = _backup_zip(_backup_dir() /
                      f"auto-{time.strftime('%Y%m%d-%H%M%S')}.zip")
    journal.append("system", f"Otomatik yedek: {res['file']}",
                   data={"files": res["files"]})
    reminders.notify("💾 Yedek", f"Otomatik yedek alındı: "
                     f"{res['file']} ({res['files']} dosya)",
                     kind="backup")


_DAILY_NOTIFY_FILE = DATA / "daily_notify.json"
_DAILY_NOTIFY_MEM: dict[str, str] = {}


def _daily_claim(key: str) -> bool:
    """Kalıcı 'günde bir kez' hakkı — app.py'deki proaktif bildirimler
    için. Eskiden bellek içi tarih karşılaştırması kullanılıyordu:
    her restart'ta sıfırlanıyor ve checkpoint bildiriminde görev
    listesi geçici boşalınca tekrar tetikleniyordu (10-20 dk'da bir
    toast spam'i). Bayrak artık data/daily_notify.json'da saklanır;
    dosya yazılamazsa süreç içi önbellek yine de tekrarları önler."""
    today = date.today().isoformat()
    if _DAILY_NOTIFY_MEM.get(key) == today:
        return False
    try:
        state = json.loads(_DAILY_NOTIFY_FILE.read_text(
            encoding="utf-8"))
        if not isinstance(state, dict):
            state = {}
    except Exception:
        state = {}
    if state.get(key) == today:
        _DAILY_NOTIFY_MEM[key] = today
        return False
    state[key] = today
    _DAILY_NOTIFY_MEM[key] = today
    try:
        _DAILY_NOTIFY_FILE.write_text(json.dumps(state),
                                      encoding="utf-8")
    except OSError:
        pass
    return True


def _maybe_checkpoint_reminder() -> None:
    """Günde bir kez yarım kalan checkpoint görevlerini hatırlatır."""
    tasks = _unfinished_checkpoints(3)
    if not tasks:
        return
    if not _daily_claim("checkpoint"):
        return
    body = ("Şu görevler yarım kalmış: " + " · ".join(tasks)
            + " — sohbette 'devam et' yazınca sürdürülebilir.")
    reminders.notify("⏸ Yarım kalan görev", body, kind="checkpoint")
    _notify.toast("JarvisCore", body[:140])
    journal.append("system", "Checkpoint hatırlatması gönderildi",
                   data={"tasks": tasks})

# Hata imzası → somut öneri eşlemesi (deterministik, model çağrısız)
_SELFIMPROVE_HINTS = (
    (("zaman aşımı", "timeout", "timed out"),
     "uzun süren işlemler timeout'a takılıyor — komutu parçala veya "
     "timeout ayarını gözden geçir"),
    (("reddedildi", "politika", "onay gerekli"),
     "sık politika reddi — mod/izin ayarlarını veya onay kurallarını "
     "gözden geçir"),
    (("bulunamadı", "not found", "no such file"),
     "sık dosya-bulunamama — önce search_files/list_dir ile doğrula"),
    (("bağlantı", "ulaşılamıyor", "connection"),
     "ağ/servis erişim sorunları — ilgili servisin çalıştığını kontrol "
     "et"),
)


def _self_improve_scan() -> list[str]:
    """Son 24 saatin journal'ından tekrarlayan hata kalıplarını bulur
    ve eşleşen somut önerileri döndürür."""
    day_ago = time.time() - 86400
    counts: dict[str, int] = {}
    try:
        for e in journal.tail(4000):
            if e.get("ts", 0) < day_ago:
                continue
            if e.get("kind") not in ("tool", "approval", "system"):
                continue
            s = str(e.get("summary", "")).lower()
            # genel hata imzası yoksa da hint kalıpları yakalar
            if not any(k in s for k in
                       ("hata", "başarısız", "error", "failed",
                        "timeout", "aşım", "reddedil", "bulunamadı",
                        "yok", "fail", "cannot", "can't")):
                continue
            for keys, hint in _SELFIMPROVE_HINTS:
                if any(k in s for k in keys):
                    counts[hint] = counts.get(hint, 0) + 1
                    break
    except Exception:
        return []
    return [f"• {hint} ({c}×)" for hint, c in
            sorted(counts.items(), key=lambda x: -x[1]) if c >= 2][:3]


def _maybe_self_improve() -> None:
    """Günde bir kez tekrarlayan hataları analiz edip ÖNERİ bildirimi
    gönderir. Kural: asla otomatik uygulama — sadece öneri.
    Hak günde bir kez claim edilir: öneri bulunamasa bile journal
    taraması günde bir kezle sınırlıdır (eskiden 30 sn'de bir
    taranıyordu)."""
    if not _daily_claim("self_improve"):
        return
    suggestions = _self_improve_scan()
    if not suggestions:
        return
    body = ("Son 24 saatte tekrarlayan sorunlar tespit edildi:\n"
            + "\n".join(suggestions)
            + "\n\nBunlar öneridir — uygulanması için onayınız gerekir.")
    reminders.notify("🔧 Self-improve önerisi", body, kind="system")
    _notify.toast("JarvisCore", body[:140])
    journal.append("system", "Self-improve önerisi üretildi",
                   data={"suggestions": suggestions})


_reminder_thread = threading.Thread(target=_reminder_loop, daemon=True,
                                     name="reminder-scheduler")
_reminder_thread.start()
# Açılış kaydı — hangi PID'nin scheduler'ları çalıştırdığı journal'dan
# doğrulanabilir (hayalet süreç / çift backend ayırt etme için).
journal.append("system", "Backend açıldı",
               data={"pid": os.getpid(), "version": APP_VERSION,
                     "surface": os.environ.get("JARVIS_SURFACE", "?")})
try:
    _clipboard.start()
except Exception:
    pass  # tkinter yoksa/GUI kapalıysa pano dinleyicisi sessizce kapalı


def _mode_enum(value: str):
    from jarviscore.policy.model import PermissionMode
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
    "quarantine_file": lambda t, b: _quarantine_tool(b),
    "forge_tool": lambda t, b: t.forge_tool(
        (b.arguments or {}).get("name", ""),
        (b.arguments or {}).get("code", ""),
        description=(b.arguments or {}).get("description", ""),
        approved=b.approved),
}


def _quarantine_tool(b) -> Any:
    """JarvisCore'un kendi karantinaya alma aracı — şüpheli/üçüncü
    taraf dosyayı taramaya gönderir; temizse otomatik onaylanır,
    bulguluysa kullanıcı onayı bekler."""
    src = b.path or b.pattern or ""
    if not src:
        return {"ok": False, "error": "path gerekli"}
    res = quarantine.submit(src, origin="jarvis-otomatik")
    if res.get("ok"):
        rec = res["record"]
        journal.append("security",
                       f"Otomatik karantina: {rec['name']} "
                       f"({rec['verdict']})", data={"id": rec["id"]})
    return res


# ---------- günlük routes/system.py'de ----------


# ---------- canlı işlem durumu routes/system.py'de ----------


# ---------- dosya gezgini + ayarlar routes/files, routes/settings'de ----------
from jarviscore.server.routes import files as _files_routes  # noqa: E402
from jarviscore.server.routes import settings as _set_routes  # noqa: E402
app.include_router(_files_routes.router)
app.include_router(_set_routes.router)


# ---------- arayüz ----------

WEB = ROOT / "src" / "jarviscore" / "web"
# --- Sohbet oturumları -------------------------------------------------------

app.mount("/static", StaticFiles(directory=WEB), name="static")

# Q7 — açılışta veri şeması migrasyonu (her adımdan önce yedek alınır).
# pytest altında/bozuk veride uygulama açılmaya devam eder; hata journal'a
# yazılır ve /api/update/check üzerinden görünür.
_MIGRATION_RESULT = None


def _pre_migrate_backup(root, version):
    """Q7 — migrate öncesi yalnızca etkilenen ayar dosyasını yedekler."""
    import os as _os
    import shutil as _shutil
    import time as _time
    if _os.environ.get("PYTEST_CURRENT_TEST") or _os.environ.get("JARVIS_SKIP_COMFY_START"):
        return None
    src = Path(root) / "settings.json"
    if not src.exists():
        return None
    bdir = Path(root) / "backups"
    try:
        bdir.mkdir(parents=True, exist_ok=True)
        dst = bdir / f"pre-migrate-v{version}-{int(_time.time())}.json"
        _shutil.copy2(src, dst)
        return str(dst)
    except Exception:
        return None


try:
    from jarviscore.core.migrations import migrate as _migrate_data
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
from jarviscore.server.routes import status as _status_routes  # noqa: E402
from jarviscore.server.routes import research as _research_routes  # noqa: E402
app.include_router(_status_routes.router)
app.include_router(_research_routes.router)

# ---------- sohbet routes/chat'de ----------
from jarviscore.server.routes import chat as _chat_routes  # noqa: F401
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
    _notify.toast("JarvisCore", "Yarim kalan is devam ettiriliyor...")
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
    _notify.toast("JarvisCore",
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
        threading.Thread(target=_resume_agent_run, args=(r,),
                         daemon=True, name="agent-resume").start()
        time.sleep(3)   # ardisik resume'lar model yuklemesini cakisirtmasin


threading.Timer(_AGENT_RESUME_DELAY, _resume_agent_runs).start()
