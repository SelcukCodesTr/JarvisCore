"""FastAPI uygulaması — JarvisCore v0.1 çekirdek API'si.

Tüm dış etki üreten istekler PolicyEngine'den geçer; kararlar günlük'e
yazılır. Çalıştırma: `uvicorn jarviscore.server.app:app --port 8765`
"""

from __future__ import annotations

import ast
import hashlib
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
from fastapi.responses import FileResponse, StreamingResponse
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
    MAX_TOOL_ROUNDS, devam_note, model_messages, normalize_path,
    parse_model_tool_call, rule_intent, run_agent, verify_claims,
)
from jarviscore.core.quarantine import quarantine                   # noqa: E402
from jarviscore.core.taskqueue import queue as task_queue           # noqa: E402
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

app = FastAPI(title="JarvisCore", version="0.1.0")

engine = PolicyEngine()
journal = Journal(DATA / "journal.jsonl")
memory = MemoryStore(DATA / "memory.json")
conversations = ConversationStore(DATA / "conversations.json")
workspaces = WorkspaceRegistry(DATA / "workspaces.json")
models = ModelInventory(DATA / "models.json")
llm = LlamaCppServer()
ollama = OllamaServer()
media = MediaService()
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
tools = ToolLayer(engine, journal)
settings = SettingsStore(DATA / "settings.json")
from jarviscore.core.persona import PersonaStore  # noqa: E402
from jarviscore.core import notify as _notify      # noqa: E402
from jarviscore.core import planner                  # noqa: E402
from jarviscore.core.reminders import (            # noqa: E402
    ReminderStore, special_days, special_label, special_names)
persona = PersonaStore(DATA / "persona.json")
tools.on_code_delta = persona.note_code_delta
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

class ChatIn(BaseModel):
    message: str
    project_id: str | None = None
    mode: str | None = None
    model: str | None = None          # envanter model id veya ollama adı
    image_path: str | None = None     # görsel anlama için resim dosyası
    image_paths: list[str] | None = None  # çoklu görsel (en fazla 4)
    conversation_id: str | None = None  # sohbet oturumu
    no_plan: bool = False             # plan modu içinde çağrıldı (özyineleme koruması)


class ProjectIn(BaseModel):
    name: str
    root_path: str
    description: str = ""


class TaskIn(BaseModel):
    title: str
    description: str = ""
    priority: str = "normal"


class TaskStatusIn(BaseModel):
    status: str


class ModeIn(BaseModel):
    mode: str
    project_id: str | None = None


class ActionIn(BaseModel):
    type: str
    path: str | None = None
    url: str | None = None
    command: str | None = None
    detail: str = ""
    approved: bool = False


class ModelAddIn(BaseModel):
    name: str
    path: str
    license: str = "unknown"
    tasks: list[str] = ["chat"]
    notes: str = ""
    size_bytes: int | None = None
    backend: str = "gguf"
    runtime_ref: str = ""


class ModelStartIn(BaseModel):
    model_id: str
    n_gpu_layers: int | None = None
    ctx_size: int = 0          # 0 = ayarlardaki varsayılanı kullan


class ToolCallIn(BaseModel):
    tool: str                       # read_file | write_file | list_dir | run_command | search_files | fetch_url
    path: str | None = None
    content: str | None = None
    command: str | None = None
    pattern: str | None = None
    url: str | None = None
    cwd: str | None = None
    old: str | None = None
    new: str | None = None
    replace_all: bool = False
    sub: str | None = None
    extra: str | None = None
    query: str | None = None
    edits: list | None = None
    code: str | None = None
    file_glob: str | None = None
    patch: str | None = None
    semantic: bool = False               # memory_search: anlamsal mod
    arguments: dict | None = None     # MCP araç argümanları (JSON nesnesi)
    approved: bool = False
    timeout: int = 60


class TtsIn(BaseModel):
    text: str
    out_path: str | None = None
    voice: str | None = None


class TranscribeIn(BaseModel):
    path: str                       # ses dosyası yolu (wav/mp3/m4a...)
    language: str | None = None     # örn. "tr"; boş = otomatik algıla
    model: str | None = None        # whisper model dizini (hız/kalite)


class VideoIn(BaseModel):
    prompt: str
    out_path: str | None = None
    frames: int | None = None       # None → ayarlardaki varsayılan
    steps: int | None = None
    height: int | None = None
    width: int | None = None
    guidance: float | None = None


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


def _load_args(model_path: str) -> dict:
    """Modeli yüklemek için (ngl, extra_args) demeti — Model Yöneticisi.

    models.auto_offload açıksa plan_model'in kararını kullanır:
    sığarsa -ngl -1, MoE ise --cpu-moe, dense ise hesaplanan katman
    sayısı. Kapalıysa kullanıcının n_gpu_layers ayarı + eski
    gpu_offload modu geçerli olur.
    """
    from jarviscore.core.model_manager import plan_model
    ctx = int(settings.get("models", "ctx_size", 8192))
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
            items.append({"text": "🌦 " + w[:120], "action": "brief"})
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


@app.get("/api/status")
def status():
    active = _active_model(prefer_chat=True)
    # llama.cpp ve Ollama probları birbirini beklemeden paralel çalışır —
    # ikisi de kapalıyken ~8sn süren seri timeout'lar ~3sn'ye iner.
    probe: dict = {}

    def _probe(name, fn):
        try:
            probe[name] = fn()
        except Exception:
            probe[name] = None

    t1 = threading.Thread(target=_probe, args=("llm", llm.status),
                          daemon=True)
    t2 = threading.Thread(target=_probe, args=("ollama", ollama.status),
                          daemon=True)
    t1.start(); t2.start()
    t1.join(timeout=8); t2.join(timeout=8)
    llm_st = probe.get("llm") or {"reachable": False, "running": False}
    oll_st = probe.get("ollama") or {"reachable": False,
                                   "installed": bool(ollama.exe)}
    return {
        "name": "JarvisCore",
        "version": "0.1.0",
        "mode": engine.mode.value,
        "llm": llm_st,
        "ollama": oll_st,
        "media": media.status(),
        "active_model": (active.name if active else None),
        "hardware": HardwareProbe.report(),
        "resources": {
            "ram_free_mb": getattr(llm, "_free_ram_mb", lambda: None)(),
            "vram_free_mb": getattr(llm, "_free_vram_mb", lambda: None)(),
            "llama_managed": llm_st.get("managed"),
            # Bizim başlatmadığımız llama-server'lar — RAM/VRAM yiyen
            # orphan süreçleri görünür kılar (tespit, otomatik öldürme yok)
            "foreign_llama": (llm.foreign_llama_servers()
                              if hasattr(llm, "foreign_llama_servers")
                              else []),
            "embed": embedder.status(),
            "embedded_msgs": archive.embedded_count(),
            "gpu": {"busy": _loadwatch.is_busy(),
                    "util": _loadwatch.status().get("util"),
                    "temp_c": _loadwatch.status().get("temp_c")},
        },
        "finance_block": "aktif — istisnasız",
    }


@app.get("/api/persona")
def get_persona(scope: str | None = None):
    """Jarvis benlik + kullanıcı profili + öğrenilenler."""
    first_ts = None
    try:
        first = journal.tail(5000)
        if first:
            first_ts = first[0].get("ts")
    except Exception:
        pass
    jarvis = persona.jarvis_stats(
        uptime_seconds=time.time() - _BOOT_TS,
        journal_first_ts=first_ts,
        test_stats=_test_stats())
    jarvis["loc"] = _loc_count()
    jarvis["loc_peak"] = persona.note_loc(jarvis["loc"])
    jarvis["name"] = "JarvisCore"
    learned = persona.entries(scope, limit=300)
    return {"jarvis": jarvis,
            "user": persona.user_profile(),
            "learned": learned,
            "counts": {"jarvis": len(persona.entries("jarvis")),
                       "user": len(persona.entries("user")),
                       "world": len(persona.entries("world"))}}


@app.delete("/api/persona/{entry_id}")
def persona_forget(entry_id: str):
    if not persona.forget(entry_id):
        raise HTTPException(404, "Kayıt bulunamadı")
    journal.append("system", f"Persona kaydı silindi: {entry_id}")
    return {"ok": True}


# ---------- hatırlatıcılar / bildirimler / onay ----------

@app.get("/api/proactive")
def proactive_context():
    """Faz 17 — proaktif bağlam: takvim + hava + onay + checkpoint."""
    items = _proactive_items()
    return {"lines": [i["text"] for i in items],
            "items": items, "count": len(items)}


@app.get("/api/reminders")
def list_reminders():
    out = []
    for r in reminders.list():
        nf = reminders.next_fire(r)
        out.append({**r, "next_fire": nf.isoformat() if nf else None})
    return {"reminders": out,
            "special_days": special_days(time.localtime().tm_year)}


class ReminderIn(BaseModel):
    text: str
    type: str = "daily"
    time: str = "09:00"
    days: list[int] | None = None
    month: int | None = None
    day: int | None = None
    date: str | None = None
    special: str | None = None
    action: str | None = None      # "video" → medya üretimi tetikler
    prompt: str | None = None      # video promptu (varsayılan: text)
    weather: bool = False          # günlük hava durumu raporu ekler
    briefing: bool = False         # günlük brifing içeriği üretir
    enabled: bool = True


def _rem_sched(body: "ReminderIn", cur_sched: dict | None = None) -> dict:
    """ReminderIn → schedule dict. 'briefing' tipi günlük+briefing
    bayrağına normalize edilir; PUT'ta formun yönetmediği anahtarlar
    (mevcut programdan) korunur."""
    sched = {"type": body.type, "time": body.time}
    if body.days:
        sched["days"] = body.days
    if body.month and body.day:
        sched["month"], sched["day"] = body.month, body.day
    if body.date:
        sched["date"] = body.date
    if body.special:
        key = _norm_special(body.special)
        if not key:
            raise HTTPException(400, f"Bilinmeyen özel gün: {body.special}")
        sched["special"] = key
    if body.action:
        sched["action"] = body.action
    if body.prompt:
        sched["prompt"] = body.prompt
    if body.weather or body.type == "weather":
        sched["type"] = "daily"
        sched["weather"] = True
    if cur_sched:
        for k, v in cur_sched.items():
            if k not in _REM_SCHED_KEYS:
                sched[k] = v
    # brifing isteği merge'den sonra — açık talep her zaman kazanır
    if body.briefing or body.type in ("briefing", "ozet", "brief"):
        sched["type"] = "daily"
        sched["briefing"] = True
    return sched


@app.post("/api/reminders")
def add_reminder(body: ReminderIn):
    sched = _rem_sched(body)
    try:
        r = reminders.add(body.text, sched, enabled=body.enabled)
    except ValueError as e:
        raise HTTPException(400, str(e))
    journal.append("system", f"Hatırlatma eklendi: {body.text[:80]}",
                   data={"reminder_id": r["id"]})
    return {"ok": True, "reminder": r}


_REM_SCHED_KEYS = {"type", "time", "days", "month", "day", "date",
                   "special", "action", "prompt", "weather"}


@app.put("/api/reminders/{rid}")
def update_reminder(rid: str, body: ReminderIn):
    cur = next((x for x in reminders.list() if x.get("id") == rid), None)
    sched = _rem_sched(body, cur_sched=(cur or {}).get("schedule"))
    try:
        r = reminders.update(rid, text=body.text, schedule=sched,
                             enabled=body.enabled)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if r is None:
        raise HTTPException(404, "Hatırlatma yok")
    journal.append("system", f"Hatırlatma güncellendi: {r['text'][:60]}")
    return {"ok": True, "reminder": r}


@app.delete("/api/reminders/{rid}")
def del_reminder(rid: str):
    if not reminders.remove(rid):
        raise HTTPException(404, "Hatırlatma yok")
    journal.append("system", f"Hatırlatma silindi: {rid}")
    return {"ok": True}


@app.post("/api/reminders/{rid}/toggle")
def toggle_reminder(rid: str, enabled: bool = True):
    if not reminders.set_enabled(rid, enabled):
        raise HTTPException(404, "Hatırlatma yok")
    return {"ok": True}


# ---------- sıcak klasörler (watch folders) ----------

class WatchIn(BaseModel):
    path: str
    pattern: str = "*"
    recursive: bool = True


@app.get("/api/gpu")
def gpu_status():
    """GPU yük/gözlem durumu — auto-pause kararı + sıcaklık/geçmiş."""
    st = _loadwatch.status()
    return {"busy": st.get("busy"), "util": st.get("util"),
            "mem_used": st.get("mem_used"), "mem_total": st.get("mem_total"),
            "temp_c": st.get("temp_c"), "power_w": st.get("power_w"),
            "external_gpu": st.get("external_gpu") or [],
            "ts": st.get("ts"), "error": st.get("error"),
            "history": _loadwatch.history(60)}


@app.get("/api/clipboard")
def clipboard_history(limit: int = 20):
    return {"items": _clipboard.history(min(limit, 100)),
            "status": _clipboard.status()}


@app.post("/api/clipboard/clear")
def clipboard_clear():
    return {"ok": True, "cleared": _clipboard.clear()}


# ---------- bot köprüsü (Telegram webhook) ----------

class BotIn(BaseModel):
    name: str = "bot"
    token: str
    chat_id: str


def _tg_send(token: str, chat_id: str, text: str) -> bool:
    """Telegram Bot API sendMessage — token path'te, secret loglanmaz."""
    import urllib.request
    try:
        body = json.dumps({"chat_id": chat_id, "text": text[:4000],
                           "disable_web_page_preview": True}).encode()
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except Exception:
        return False


@app.get("/api/bots")
def bots_list():
    return {"bots": _bots.list_bots()}


@app.post("/api/bots")
def bots_add(body: BotIn):
    res = _bots.add(body.name, body.token, body.chat_id)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error"))
    journal.append("system", f"Bot kaydedildi: {res['bot']['name']}",
                   data={"bot_id": res["bot"]["id"]})
    return res


@app.delete("/api/bots/{bot_id}")
def bots_remove(bot_id: str):
    if not _bots.remove(bot_id):
        raise HTTPException(404, "Bot kaydı yok")
    return {"ok": True}


@app.post("/api/bots/{bot_id}/toggle")
def bots_toggle(bot_id: str, enabled: bool = True):
    if not _bots.set_enabled(bot_id, enabled):
        raise HTTPException(404, "Bot kaydı yok")
    return {"ok": True}


@app.post("/api/bots/{bot_id}/test")
def bots_test(bot_id: str):
    """Kayıtlı chat_id'ye test mesajı gönderir."""
    for b in _bots._load():
        if b["id"] == bot_id:
            ok = _tg_send(b["token"], b["chat_id"],
                          "✅ Jarvis bot köprüsü çalışıyor.")
            return {"ok": ok}
    raise HTTPException(404, "Bot kaydı yok")


@app.post("/api/bot/{token}/update")
def bot_update(token: str, body: dict):
    """Telegram webhook ucu — token URL'de sır gibi davranılır.

    Hemen 200 döner; sohbet işçi thread'de koşar, cevap Bot API ile
    chat_id'ye geri gönderilir. Yalnızca kayıtlı+enabled bot ve
    eşleşen chat_id kabul edilir.
    """
    bot = _bots.by_token(token)
    upd = _bots.parse_update(body)
    if not bot or not bot.get("enabled") or not upd:
        return {"ok": True}
    if upd["chat_id"] != bot.get("chat_id"):
        return {"ok": True}   # yabancı chat — sessizce yut

    def worker():
        try:
            body_in = ChatIn(message=upd["text"],
                             conversation_id=bot.get("conversation_id"))
            res = _persist_chat(body_in, _chat_impl(body_in))
            cid = res.get("conversation_id")
            if cid:
                _bots.set_conversation(bot["id"], cid)
            reply = res.get("reply") or "(yanıt yok)"
            _tg_send(token, upd["chat_id"], reply)
            journal.append("bot", f"Bot mesajı: {upd['text'][:80]}",
                           data={"bot": bot["name"]})
        except Exception as e:  # noqa: BLE001
            journal.append("bot", f"Bot işçisi hatası: {e}",
                           data={"bot": bot.get("name")})

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


# ---------- durum snapshot'ları ----------

class SnapIn(BaseModel):
    name: str = ""


def _capture_state() -> dict:
    """Geri yüklenebilir durum: tüm ayarlar + aktif model + politika."""
    try:
        active = json.loads(ACTIVE_MODEL_FILE.read_text(
            encoding="utf-8")) if ACTIVE_MODEL_FILE.exists() else None
    except Exception:
        active = None
    return {"settings": settings.all(), "active_model": active,
            "policy_mode": engine.mode.value}


@app.get("/api/snapshots")
def snaps_list():
    return {"snapshots": _snaps.list_snaps()}


@app.post("/api/snapshots")
def snaps_create(body: SnapIn):
    res = _snaps.create(body.name, _capture_state())
    journal.append("system", f"Snapshot alındı: {res['snapshot']['name']}")
    return res


@app.post("/api/snapshots/{sid}/restore")
def snaps_restore(sid: str):
    s = _snaps.get(sid)
    if not s:
        raise HTTPException(404, "Snapshot yok")
    data = s.get("data") or {}
    for grp, vals in (data.get("settings") or {}).items():
        if isinstance(vals, dict):
            settings.update(grp, vals)
    if data.get("active_model") is not None:
        ACTIVE_MODEL_FILE.write_text(
            json.dumps(data["active_model"], ensure_ascii=False),
            encoding="utf-8")
    pm = data.get("policy_mode")
    if pm:
        try:
            engine.set_mode(_mode_enum(str(pm)))
        except Exception:
            pass
    journal.append("system", f"Snapshot geri yüklendi: {s['name']}",
                   data={"snapshot_id": sid})
    return {"ok": True, "restored": s["name"]}


@app.delete("/api/snapshots/{sid}")
def snaps_remove(sid: str):
    if not _snaps.remove(sid):
        raise HTTPException(404, "Snapshot yok")
    return {"ok": True}


# ---------------------------------------------------------------------------
# data/ yedekleme — zip export + güvenli import (üzerine yazmaz)
# ---------------------------------------------------------------------------

def _backup_dir() -> Path:
    """Yedek dizini — DATA'ya bağlı (testlerde monkeypatch'lenebilir)."""
    return DATA / "backups"


_BACKUP_SKIP = {"backups", "__pycache__", ".git"}


def _backup_zip(target: Path) -> dict:
    import zipfile
    _backup_dir().mkdir(parents=True, exist_ok=True)
    n = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in DATA.rglob("*"):
            if not f.is_file():
                continue
            rel = f.relative_to(DATA)
            if rel.parts and (rel.parts[0] in _BACKUP_SKIP
                              or rel.parts[0].startswith("_restore")):
                continue
            z.write(f, rel.as_posix())
            n += 1
    return {"ok": True, "file": target.name, "files": n,
            "size_mb": round(target.stat().st_size / 1e6, 2)}


@app.post("/api/backup")
def backup_create():
    """data/ klasörünün tamamını zip olarak yedekler."""
    ts = time.strftime("%Y%m%d-%H%M%S")
    target = _backup_dir() / f"jarviscore-{ts}.zip"
    res = _backup_zip(target)
    journal.append("system", f"Yedek alındı: {res['file']}",
                   data={"files": res["files"]})
    return res


@app.get("/api/backups")
def backups_list():
    _backup_dir().mkdir(parents=True, exist_ok=True)
    items = [{"name": f.name,
              "size_mb": round(f.stat().st_size / 1e6, 2),
              "created": f.stat().st_mtime}
             for f in sorted(_backup_dir().glob("*.zip"),
                             key=lambda x: x.stat().st_mtime,
                             reverse=True)]
    return {"backups": items}


@app.get("/api/backups/{name}/download")
def backup_download(name: str):
    from fastapi.responses import FileResponse
    safe = Path(name).name
    f = _backup_dir() / safe
    if not f.is_file() or f.suffix != ".zip":
        raise HTTPException(404, "Yedek yok")
    return FileResponse(f, filename=safe,
                        media_type="application/zip")


@app.post("/api/backups/{name}/restore")
def backup_restore(name: str):
    """Yedeği data/_restore_<ts>/ altına açar — mevcut veriye DOKUNMAZ.

    Kullanıcı dosyaları karşılaştırıp elle taşır; yanlışlıkla üzerine
    yazma riski yok."""
    import zipfile
    safe = Path(name).name
    f = _backup_dir() / safe
    if not f.is_file() or f.suffix != ".zip":
        raise HTTPException(404, "Yedek yok")
    dest = DATA / f"_restore_{int(time.time())}"
    dest.mkdir(parents=True, exist_ok=False)
    n = 0
    with zipfile.ZipFile(f) as z:
        for info in z.infolist():
            # path traversal koruması
            rel = Path(info.filename)
            if rel.is_absolute() or ".." in rel.parts:
                continue
            z.extract(info, dest)
            n += 1
    journal.append("system", f"Yedek geri yükleme klasörü: {dest.name}",
                   data={"backup": safe, "files": n})
    return {"ok": True, "restored_to": str(dest), "files": n,
            "note": "Mevcut data/ üzerine yazılmadı — dosyaları elle "
                    "karşılaştırıp taşıyın."}


@app.get("/api/events")
def events_stream():
    """SSE olay akışı — veri değişince istemciye anında haber verir.

    Periyodik yoklama yok: journal/notify/model değişimleri
    `core/events.publish` ile itilir; istemci ilgili paneli tazeler.
    """
    q = _events.subscribe()

    def gen():
        try:
            yield "retry: 3000\n\n"
            while True:
                try:
                    msg = q.get(timeout=25)
                    yield f"data: {msg}\n\n"
                except queue.Empty:
                    yield ": ping\n\n"   # bağlantı canlı tutma
        finally:
            _events.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


@app.get("/api/watch")
def watch_list():
    return {"watches": _watchfolders.list_watches()}


@app.post("/api/watch")
def watch_add(body: WatchIn):
    res = _watchfolders.add(body.path, pattern=body.pattern,
                            recursive=body.recursive)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "Eklenemedi"))
    journal.append("system", f"Watch folder: {body.path}",
                   data={"watch_id": res["watch"]["id"]})
    return res


@app.delete("/api/watch/{wid}")
def watch_remove(wid: str):
    if not _watchfolders.remove(wid):
        raise HTTPException(404, "İzleme kaydı yok")
    return {"ok": True}


@app.post("/api/watch/{wid}/toggle")
def watch_toggle(wid: str, enabled: bool = True):
    if not _watchfolders.set_enabled(wid, enabled):
        raise HTTPException(404, "İzleme kaydı yok")
    return {"ok": True}


@app.get("/api/watch/scan")
def watch_scan_now():
    """Anında tara — scheduler'ı beklemeden yeni dosyaları getir."""
    return {"events": _watchfolders.scan()}


@app.get("/api/codegraph")
def codegraph(path: str):
    """Python bağımlılık grafiği — kök altındaki .py import kenarları."""
    from jarviscore.core import codegraph as _cg
    p = Path(path).resolve()
    action = Action(type=ActionType.READ_LOCAL, path=str(p))
    d = engine.evaluate(action)
    if not d.allowed:
        _journal_decision(action, d)
        raise HTTPException(403, d.reason)
    res = _cg.build(p)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "Grafik kurulamadı"))
    return res


@app.get("/api/notifications")
def list_notifications(unread: bool = False):
    return {"notifications": reminders.notifications(unread_only=unread),
            "unread": len(reminders.notifications(unread_only=True))}


@app.post("/api/notifications/read")
def read_notifications():
    return {"ok": True, "marked": reminders.mark_all_read()}


@app.post("/api/test-notify")
def test_notify():
    """Toast + uygulama bildirimi testi."""
    n = reminders.notify("JarvisCore testi", "Bildirim sistemi çalışıyor.",
                         kind="test")
    ok = _notify.toast("JarvisCore", "Bildirim testi — sistem çalışıyor.")
    return {"ok": True, "toast": ok, "notification": n}


@app.get("/api/pending")
def pending_actions():
    return {"pending": _pending_summary(), "count": len(_pending_tools)}


@app.post("/api/approve")
def approve_actions():
    return {"reply": _approve_pending(), "count": len(_pending_tools)}


@app.post("/api/reject")
def reject_actions():
    return {"reply": _reject_pending()}


@app.post("/api/pending/{idx}/approve")
def pending_approve_one(idx: int):
    """Tek bir bekleyen işlemi onaylayıp çalıştırır."""
    kw = _pending_pop(idx)
    if kw is None:
        raise HTTPException(404, "Bekleyen işlem yok veya süresi doldu")
    try:
        line = _exec_pending_kw(kw)
    except Exception as e:  # noqa: BLE001
        line = f"⚠ İşlem hatası: {e}"
    return {"reply": line, "count": len(_pending_tools)}


@app.post("/api/pending/{idx}/reject")
def pending_reject_one(idx: int):
    """Tek bir bekleyen işlemi reddeder."""
    kw = _pending_pop(idx)
    if kw is None:
        raise HTTPException(404, "Bekleyen işlem yok veya süresi doldu")
    return {"reply": "İşlem reddedildi.", "count": len(_pending_tools)}


def _voice_brief(text: str) -> None:
    """Brifingi Piper TTS ile seslendirip arka planda oynatır."""
    try:
        short = re.sub(r"[#*`\[\]]", "", text)[:600]
        out = str(Path(r"E:\JarvisCoreModels\out")
                  / f"brief_{int(time.time())}.wav")
        res = media.synthesize(short, out_path=out, voice=_tts_voice())
        if res.get("ok") and Path(out).exists():
            subprocess.Popen(
                ["powershell", "-NoProfile", "-Command",
                 f"(New-Object Media.SoundPlayer '{out}').PlaySync()"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            journal.append("media", "Sesli brifing oynatıldı",
                           data={"path": out})
    except Exception:
        pass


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
            res = _chat_impl(ChatIn(message=f"[Zamanlanmış görev] {prompt}"))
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
    _notify.toast("JarvisCore", f"{title} — {body[:140]}")
    journal.append("reminder", f"Hatırlatma ateşlendi: {rem['text'][:100]}",
                   data={"reminder_id": rem["id"]})
    reminders.mark_fired(rem["id"])


def _video_done_hook(job: dict) -> None:
    """Video işi bitince bildirim + toast (media.on_job_done)."""
    jid = job.get("id", "?")
    ok = job.get("status") == "done"
    out = job.get("out") or (job.get("result") or {}).get("out", "")
    if ok:
        reminders.notify("🎬 Video hazır",
                         f"İş {jid} tamamlandı. Çıktı: {out}",
                         kind="media")
        _notify.toast("JarvisCore", f"Video hazır: {jid}")
    else:
        err = (job.get("result") or {}).get("error", "bilinmeyen")
        reminders.notify("🎬 Video başarısız",
                         f"İş {jid}: {err}", kind="media")
        _notify.toast("JarvisCore", f"Video hatası: {jid}")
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


_LAST_CKPT_NOTIFY = ""


def _maybe_checkpoint_reminder() -> None:
    """Günde bir kez yarım kalan checkpoint görevlerini hatırlatır."""
    global _LAST_CKPT_NOTIFY
    tasks = _unfinished_checkpoints(3)
    if not tasks:
        _LAST_CKPT_NOTIFY = ""
        return
    today = date.today().isoformat()
    if _LAST_CKPT_NOTIFY == today:
        return
    _LAST_CKPT_NOTIFY = today
    body = ("Şu görevler yarım kalmış: " + " · ".join(tasks)
            + " — sohbette 'devam et' yazınca sürdürülebilir.")
    reminders.notify("⏸ Yarım kalan görev", body, kind="checkpoint")
    _notify.toast("JarvisCore", body[:140])
    journal.append("system", "Checkpoint hatırlatması gönderildi",
                   data={"tasks": tasks})


_LAST_SELFIMPROVE = ""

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
    gönderir. Kural: asla otomatik uygulama — sadece öneri."""
    global _LAST_SELFIMPROVE
    today = date.today().isoformat()
    if _LAST_SELFIMPROVE == today:
        return
    suggestions = _self_improve_scan()
    if not suggestions:
        return
    _LAST_SELFIMPROVE = today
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
try:
    _clipboard.start()
except Exception:
    pass  # tkinter yoksa/GUI kapalıysa pano dinleyicisi sessizce kapalı


@app.get("/api/self-improve")
def self_improve_history(limit: int = 5):
    """Kayıtlı self-improve önerilerinin geçmişi (journal'dan)."""
    out = []
    try:
        for e in reversed(journal.tail(5000)):
            if e.get("kind") != "system":
                continue
            if "self-improve" not in str(e.get("summary", "")).lower():
                continue
            sugs = (e.get("data") or {}).get("suggestions") or []
            out.append({"ts": e.get("ts", 0),
                        "when": time.strftime(
                            "%d.%m %H:%M",
                            time.localtime(e.get("ts", 0))),
                        "suggestions": [str(s) for s in sugs]})
            if len(out) >= limit:
                break
    except Exception:
        pass
    return {"items": out}


_BRIEF_CACHE: dict = {"ts": 0.0, "reply": ""}
_BRIEF_TTL = 600  # sn — brifing hesabı journal taraması yapar, sık poll'e karşı


@app.get("/api/brief")
def brief():
    """Günlük brifing — açılışta proaktif banner için."""
    try:
        if time.time() - _BRIEF_CACHE["ts"] < _BRIEF_TTL \
                and _BRIEF_CACHE["reply"]:
            return {"reply": _BRIEF_CACHE["reply"],
                    "date": time.strftime("%Y-%m-%d"), "cached": True}
        reply = _brief_reply().get("reply", "")
        _BRIEF_CACHE["ts"], _BRIEF_CACHE["reply"] = time.time(), reply
        return {"reply": reply, "date": time.strftime("%Y-%m-%d")}
    except Exception as e:
        return {"reply": "", "date": time.strftime("%Y-%m-%d"),
                "error": str(e)}


@app.get("/api/gpu")
def gpu_stats():
    """Canlı GPU istatistiği — nvidia-smi ile (varsa)."""
    try:
        out = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        ).stdout.strip()
        u, mu, mt, t = [x.strip() for x in out.split(",")]
        return {"ok": True, "util_pct": int(u), "mem_used_mb": int(mu),
                "mem_total_mb": int(mt), "temp_c": int(t)}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


@app.get("/api/policy/mode")
def get_mode():
    return {"mode": engine.mode.value}


@app.post("/api/policy/mode")
def set_mode(body: ModeIn):
    try:
        m = _mode_enum(body.mode)
    except ValueError:
        raise HTTPException(400, f"Geçersiz mod: {body.mode}")
    engine.set_mode(m)
    # kalıcılaştır — aksi halde yeniden başlatmada varsayılana döner
    settings.update("policy", {"mode": m.value})
    if body.project_id:
        workspaces.set_mode(body.project_id, m.value)
    journal.append("system", f"Yetki modu değiştirildi: {m.value}",
                   data={"mode": m.value, "project_id": body.project_id})
    return {"mode": m.value}


def _mode_enum(value: str):
    from jarviscore.policy.model import PermissionMode
    return PermissionMode(value)


@app.post("/api/policy/evaluate")
def evaluate(body: ActionIn):
    try:
        atype = ActionType(body.type)
    except ValueError:
        raise HTTPException(400, f"Geçersiz eylem türü: {body.type}")
    action = Action(type=atype, path=body.path, url=body.url,
                    command=body.command, detail=body.detail,
                    approved=body.approved)
    decision = engine.evaluate(action)
    _journal_decision(action, decision)
    return decision.to_dict()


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


@app.post("/api/tools/call")
def tool_call(body: ToolCallIn):
    fn = _TOOL_MAP.get(body.tool)
    if not fn:
        raise HTTPException(400, f"Bilinmeyen araç: {body.tool}. "
                            f"Seçenekler: {sorted(_TOOL_MAP)}")
    result = fn(tools, body)
    return result.to_dict()


class CheckpointIn(BaseModel):
    repo: str = "."
    project_id: str | None = None


@app.post("/api/git/checkpoint")
def git_checkpoint(body: CheckpointIn):
    """Git checkpoint — `/checkpoint` komutunun REST karşılığı.

    Değişiklik yoksa commit atmaz; varsa add+commit RUN_COMMAND
    politika kapısından geçer (kısıtlı modda onay kuyruğuna düşer).
    """
    return _checkpoint_reply(body.repo, body.project_id)


# ---------- sohbet ----------

_pending_tools: list[dict] = []   # onay bekleyen araç çağrıları (kuyruk)
_PENDING_FILE = DATA / "pending_approvals.json"
_PENDING_TTL_S = 30 * 60          # 30 dk sonra bekleyen onaylar düşer


def _pending_load() -> None:
    """Restart'ta kaybolmasın diye bekleyen onayları diskten yükle."""
    global _pending_tools
    try:
        raw = json.loads(_PENDING_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            _pending_tools = [p for p in raw
                              if isinstance(p, dict)
                              and time.time() - float(
                                  p.get("_ts", 0)) < _PENDING_TTL_S]
    except (OSError, ValueError):
        pass


_PENDING_LAST_COUNT = 0


def _pending_save() -> None:
    global _PENDING_LAST_COUNT
    try:
        _PENDING_FILE.write_text(
            json.dumps(_pending_tools, ensure_ascii=False, indent=1),
            encoding="utf-8")
    except OSError:
        pass
    # Yeni onay kuyruğa girdiğinde kullanıcıyı haberdar et — uygulama
    # kapalı/odakta değilken bile Windows toast + uygulama bildirimi.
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
    now = time.time()
    keep = [p for p in _pending_tools
            if now - float(p.get("_ts", now)) < _PENDING_TTL_S]
    n = len(_pending_tools) - len(keep)
    if n:
        _pending_tools = keep
        _pending_save()
    return n


_pending_load()
_DEFAULT_CONV_ID: dict[str, str] = {}  # project_id → varsayılan
                                       # konuşma id'si (id'siz mesajlar
                                       # proje/proje'siz tek sohbette)


_HELP_TEXT = """Komutlar (sohbetten, model gerekmez):

• `/ls [yol]` — klasör listele. Ör: `/ls C:\\JarvisCore`
• `/oku <yol>` — dosya oku. Ör: `/oku src\\jarviscore\\policy\\engine.py`
• `/yaz <yol> <içerik>` — dosya yaz/güncelle (diff gösterilir).
  Ör: `/yaz C:\\proje\\not.txt Merhaba dunya`
  Boşluklu yol için tırnak: `/yaz "C:\\Belgelerim\\not.txt" içerik`
• `/calistir <komut>` — terminal komutu çalıştır. Ör: `/calistir dir C:\\proje`
• `/ara <desen> [yol]` — dosya ara. Ör: `/ara *.py C:\\JarvisCore\\src`
• `/konus <metin>` — metni Türkçe sesle WAV'e çevir (Piper TTS)
• `/dinle <ses-yolu>` — ses dosyasını metne çevir (Whisper STT)
• `/video <prompt>` — metinden kısa video üretimini başlat (Wan2.2)
• `/model <ad>` — aktif modeli değiştir. Ör: `/model ornith`
• `/modeller` — model envanterini listele
• `/onay` / `/onay-tum` / `/reddet` — onay bekleyen işlemleri onayla veya iptal et.
• `/ozet` — son 24 saatin brifingi (sohbet, dosyalar, kararlar).
• `/rapor [gün]` — son N günün (varsayılan 7) markdown aktivite raporu;
  `data/reports/` altına dosya olarak kaydedilir.
• `/hatirlat <metin> | <tip> <saat> [ek]` — hatırlatma/otomasyon kur.
• `/derin <mesaj>` — isteği derin profile sahip modele zorla (Ornith).
• `/test` — proje kökünde `python -m pytest -q` çalıştır.
• `/pano` — son kopyalanan metinleri listele (akıllı pano geçmişi).
• `/checkpoint [klasör]` — git reposunda değişiklikleri commit'le.
• `/ruh [mod]` — kişilik/mizah modu: kuru, normal, espri, resmi, ruh.
• `/plan <istek>` — çok adımlı işi alt adımlara bölüp sırayla çalıştır.
  Tipler: `gunluk`, `haftalik` (ek: gun listesi "0-4" veya "pzt,car"),
  `yillik` (ek: "AA-GG"), `birkez` (ek: "YYYY-MM-DD"),
  `ozel:<gun-adi>` (örn. `ozel:ramazan_bayrami`), `brifing` (günlük özet),
  `video` (ek: prompt — zamanlanmış video üretimi),
  `zincir` (ek: isteğe bağlı gün listesi — haftalık çok bölümlü brifing:
  aktivite + proje sağlığı + hatırlatmalar + özel gün).
  Ör: `/hatirlat Sabah ozeti gonder | brifing 08:00`
      `/hatirlat Toplanti | haftalik 09:00 0,2,4`
      `/hatirlat Haftalik brifing | zincir 09:00`

Yetki: her komut önce politika motorundan geçer. Riskli eylemler
(sistem klasörü, korumalı proje, silme, kurulum vb.) önce onay ister;
finansal hedefler her zaman engellenir. Mod: Yasak / Kısıtlı / Serbest."""


def _split_first_arg(s: str) -> tuple[str, str]:
    """İlk argümanı ayıklar; çift tırnak içindeki boşlukları korur.

    `/yaz "C:\\a b\\f.txt" içerik` → ("C:\\a b\\f.txt", "içerik")
    `/yaz C:\\a\\f.txt içerik`    → ("C:\\a\\f.txt", "içerik")
    """
    s = s.strip()
    if s.startswith('"'):
        end = s.find('"', 1)
        if end != -1:
            return s[1:end], s[end + 1:].strip()
    parts = s.split(None, 1)
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[1]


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
    body = ToolCallIn(**{**{k: v for k, v in kw.items()
                            if k not in ("kind", "spec")},
                         "approved": True})
    result = _TOOL_MAP[body.tool](tools, body)
    return _format_tool_result(result)


def _approve_pending() -> str:
    """Kuyruktaki tüm bekleyen işlemleri onaylar; özet metin döner."""
    global _pending_tools
    _pending_prune()
    if not _pending_tools:
        return "Onay bekleyen bir işlem yok. `/yardim` ile komutlara bakabilirsiniz."
    pending = list(_pending_tools)
    _pending_tools = []
    _pending_save()
    lines = [_exec_pending_kw(kw) for kw in pending]
    head = (f"✅ {len(pending)} onaylı işlem:" if len(pending) > 1 else "")
    return head + "\n".join(lines)


def _reject_pending() -> str:
    global _pending_tools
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
    for i, kw in enumerate(_pending_tools):
        if kw.get("kind") == "reminder":
            spec = kw.get("spec") or {}
            out.append({"kind": "reminder", "idx": i,
                        "desc": f"⏰ {spec.get('text', '')[:100]}"})
        else:
            out.append({"kind": "tool", "idx": i,
                        "tool": kw.get("tool"),
                        "desc": (kw.get("path") or kw.get("command")
                                 or kw.get("url") or "")[:120]})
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
        _pending_tools.append({"tool": "run_command", "command": cmd,
                               "_ts": time.time()})
        _pending_save()
        out += (f"\n_(bekleyen onay: {len(_pending_tools)} — "
                "`/onay` onaylar)_")
    journal.append("system", f"Git checkpoint: {repo}",
                   data={"repo": repo, "ok": result.ok})
    return {"reply": f"💾 Checkpoint → `{repo}`\n{out}",
            "backend": "arac", "tool": result.to_dict()}


def _tool_reply(msg: str, project_id: str | None = None):
    """'/komut' önekli mesajları araç katmanına yönlendirir."""
    global _pending_tools
    low = msg.strip().lower()

    if low in ("/yardim", "/help", "yardim", "help", "?"):
        return {"reply": _HELP_TEXT, "backend": "arac"}

    if low in ("/onay", "/approve", "/onay-tum", "/onay-tumu",
               "/onayla", "/approve-all", "onay"):
        return {"reply": _approve_pending(), "backend": "arac"}
    if low in ("/reddet", "/deny", "reddet"):
        return {"reply": _reject_pending(), "backend": "arac"}

    parts = msg.strip().split(None, 1)
    cmd = parts[0].lower() if parts else ""
    arg = parts[1] if len(parts) > 1 else ""

    def run(**kw):
        global _pending_tools
        body = ToolCallIn(**kw)
        result = _TOOL_MAP[body.tool](tools, body)
        data = result.data
        if data.get("pending_approval"):
            _pending_tools.append({k: v for k, v in kw.items()
                                   if v is not None})
            _pending_tools[-1]["_ts"] = time.time()
            _pending_save()
        return {"reply": _format_tool_result(result), "backend": "arac",
                "tool": result.to_dict()}

    def usage(text: str):
        return {"reply": f"Kullanım hatası: {text}\n\n{_HELP_TEXT}",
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
    if cmd == "/hatirlat":
        return _hatirlat_command(arg)
    if cmd == "/ruh":
        return _ruh_command(arg)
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
        return {"reply": f"🎬 Video üretimi başlatıldı (iş: "
                         f"`{res.get('job_id')}`). Durum: "
                         f"`/api/media/video/{res.get('job_id')}` — "
                         "birkaç dakika sürebilir.",
                "backend": "medya",
                "artifacts": [{"type": "video_job",
                               "job_id": res.get("job_id")}]}
    if cmd in ("/arastir", "/arastirma", "/research",
               "/araştır", "/araştırma"):
        return None  # araştırma modu normal akışta yakalanır (Faz 18)
    if cmd.startswith("/"):
        return {"reply": f"Bilinmeyen komut: {cmd}. `/yardim` yazın.", "backend": "arac"}
    return None


_WEEKDAY_TR = {"pazartesi": 0, "salı": 1, "sali": 1, "çarşamba": 2,
               "carsamba": 2, "perşembe": 3, "persembe": 3,
               "cuma": 4, "cumartesi": 5, "pazar": 6}

_WEEKDAY_ABBR = {"pzt": 0, "sal": 1, "çar": 2, "car": 2, "per": 3,
                 "cum": 4, "cmt": 5, "paz": 6}

_SPECIAL_ALIASES = {
    "ramazan bayramı": "dini:ramazan_bayrami",
    "ramazan bayrami": "dini:ramazan_bayrami",
    "kurban bayramı": "dini:kurban_bayrami",
    "kurban bayrami": "dini:kurban_bayrami",
    "arefe": "dini:arefe_gunu",
    "arefe günü": "dini:arefe_gunu",
    "mevlid": "dini:mevlid_kandili",
    "mevlid kandili": "dini:mevlid_kandili",
    "berat": "dini:berat_kandili",
    "kadir": "dini:kadir_gecesi",
    "kadir gecesi": "dini:kadir_gecesi",
    "regail": "dini:regail_kandili",
    "regaib": "dini:regail_kandili",
    "regail kandili": "dini:regail_kandili",
    "regaib kandili": "dini:regail_kandili",
    "yılbaşı": "resmi:yilbasi",
    "yilbasi": "resmi:yilbasi",
    "cumhuriyet": "resmi:cumhuriyet_bayrami",
    "cumhuriyet bayramı": "resmi:cumhuriyet_bayrami",
    "23 nisan": "resmi:ulusal_egemenlik_ve_cocuk_bayrami",
    "ulusal egemenlik": "resmi:ulusal_egemenlik_ve_cocuk_bayrami",
    "19 mayıs": "resmi:ataturku_anma_genclik_ve_spor_bayrami",
    "30 ağustos": "resmi:zafer_bayrami",
    "15 temmuz": "resmi:demokrasi_ve_milli_birlik_gunu",
    "1 mayıs": "resmi:emek_ve_dayanisma_gunu",
    "anneler günü": "resmi:anneler_gunu",
    "babalar günü": "resmi:babalar_gunu",
    "öğretmenler günü": "resmi:ogretmenler_gunu",
    "ogretmenler gunu": "resmi:ogretmenler_gunu",
}


def _norm_special(key: str) -> str | None:
    k = str(key or "").strip().lower()
    if k in special_names():
        return k
    return _SPECIAL_ALIASES.get(k)


def _ruh_command(arg: str):
    """`/ruh [mod]` — kişilik/mizah modunu göster veya değiştir.

    Modlar: kuru (varsayılan, ince mizah), normal, espri (enerjik),
    resmi (mesafeli), ruh (tam kişilik).
    """
    mods = ["kuru", "normal", "espri", "resmi", "ruh"]
    cur = settings.get("chat", "personality", "kuru")
    arg = arg.strip().lower()
    if not arg:
        return {"reply": (f"🎭 Ruh modu: **{cur}**\n"
                          f"Seçenekler: {', '.join(f'`{m}`' for m in mods)}\n"
                          f"Değiştir: `/ruh <mod>` — örn: `/ruh espri`"),
                "backend": "arac"}
    if arg not in mods:
        return {"reply": (f"Bilinmeyen ruh modu: {arg}\n"
                          f"Geçerli: {', '.join(mods)}"),
                "backend": "arac"}
    settings.update("chat", {"personality": arg})
    journal.append("system", f"Ruh modu değiştirildi: {cur} → {arg}")
    return {"reply": f"🎭 Ruh modu **{arg}** olarak ayarlandı — "
                     f"bundan sonraki yanıtlar bu kişilikte.",
            "backend": "arac"}


def _hatirlat_command(arg: str):
    """`/hatirlat metin | tip saat [ek]` — doğrudan hatırlatma kurar
    (onay gerekmez; kullanıcı zaten açıkça komut verdi)."""
    if "|" not in arg:
        return {"reply": "Kullanım: `/hatirlat <metin> | <tip> <saat> [ek]`\n"
                "Tipler: gunluk, haftalik, yillik, birkez, ozel:<ad>, "
                "brifing, hava, video, zincir",
                "backend": "arac"}
    text, spec_str = arg.split("|", 1)
    text = text.strip()
    parts = spec_str.strip().split()
    if len(parts) < 2:
        return {"reply": "Zamanlama eksik: `<tip> <saat>` gerekli.",
                "backend": "arac"}
    typ, hm = parts[0].lower(), parts[1]
    ek = " ".join(parts[2:]) if len(parts) > 2 else ""
    if not re.match(r"^\d{1,2}:\d{2}$", hm):
        return {"reply": f"Geçersiz saat: {hm} (HH:MM bekleniyor).",
                "backend": "arac"}

    intent = {"text": text, "type": typ, "time": hm}
    if typ == "haftalik":
        days = []
        for tok in re.split(r"[,\s]+", ek):
            tok = tok.strip().lower()
            if not tok:
                continue
            if tok in _WEEKDAY_TR:
                days.append(_WEEKDAY_TR[tok])
            elif tok in _WEEKDAY_ABBR:
                days.append(_WEEKDAY_ABBR[tok])
            elif tok == "ici":
                days = list(range(5))
            elif tok == "sonu":
                days = [5, 6]
            elif tok.isdigit() and 0 <= int(tok) <= 6:
                days.append(int(tok))
            elif "-" in tok:
                try:
                    a, b = tok.split("-")
                    days.extend(range(int(a), int(b) + 1))
                except ValueError:
                    pass
        if days:
            intent["days"] = sorted(set(days))
    elif typ == "yillik" and re.match(r"^\d{1,2}-\d{1,2}$", ek):
        m_, d_ = ek.split("-")
        intent.update(month=int(m_), day=int(d_))
    elif typ == "birkez":
        intent.update(type="once", date=ek or
                      time.strftime("%Y-%m-%d"))
    elif typ.startswith("ozel:"):
        intent.update(type="special",
                      special=typ[5:].replace("_", " "))
    elif typ in ("brifing", "ozet", "briefing"):
        intent.update(type="briefing")
    elif typ in ("hava", "weather"):
        intent.update(type="weather")
    elif typ == "video":
        # zamanlanmış medya üretimi: ek = prompt (yoksa metin)
        intent.update(type="video", prompt=ek or text)
    elif typ in ("zincir", "chain", "haftalik-ozet"):
        # çok adımlı haftalık brifing — ek isteğe bağlı gün listesi
        days = []
        for tok in re.split(r"[,\s]+", ek):
            tok = tok.strip().lower()
            if tok in _WEEKDAY_TR:
                days.append(_WEEKDAY_TR[tok])
            elif tok in _WEEKDAY_ABBR:
                days.append(_WEEKDAY_ABBR[tok])
            elif tok.isdigit() and 0 <= int(tok) <= 6:
                days.append(int(tok))
        intent.update(type="chain", days=sorted(set(days)) or [0])
    elif typ in ("gunluk", "daily"):
        intent["type"] = "daily"

    # Onay kuyruğuna değil doğrudan ekle — kullanıcı komutu zaten onay.
    try:
        sched_type = intent.get("type", "daily")
        if sched_type == "briefing":
            sched = {"type": "daily", "time": hm, "briefing": True}
        elif sched_type == "weather":
            sched = {"type": "daily", "time": hm, "weather": True}
        elif sched_type == "once":
            sched = {"type": "once", "time": hm,
                     "date": intent.get("date", "")}
        elif sched_type == "weekly":
            sched = {"type": "weekly", "time": hm,
                     "days": intent.get("days") or []}
            if not sched["days"]:
                return {"reply": "Haftalık için gün gerekli: "
                        "`/hatirlat metin | haftalik 09:00 pzt,car`",
                        "backend": "arac"}
        elif sched_type == "yearly":
            sched = {"type": "yearly", "time": hm,
                     "month": intent.get("month"), "day": intent.get("day")}
        elif sched_type == "video":
            sched = {"type": "daily", "time": hm, "action": "video",
                     "prompt": intent.get("prompt") or text}
        elif sched_type == "chain":
            sched = {"type": "weekly", "time": hm,
                     "days": intent.get("days") or [0],
                     "action": "chain"}
        elif sched_type == "special":
            key = _norm_special(intent.get("special", ""))
            if not key:
                return {"reply": f"Bilinmeyen özel gün: "
                        f"{intent.get('special')}", "backend": "arac"}
            sched = {"type": "special", "time": hm, "special": key,
                     "label": special_label(key)}
        else:
            sched = {"type": "daily", "time": hm}
        r = reminders.add(text, sched)
    except Exception as e:
        return {"reply": f"Hatırlatma kurulamadı: {e}", "backend": "arac"}
    nf = reminders.next_fire(r)
    when = nf.strftime("%d.%m.%Y %H:%M") if nf else "?"
    journal.append("system", f"Hatırlatma kuruldu: {text[:80]}",
                   data={"reminder_id": r["id"]})
    return {"reply": f"⏰ Hatırlatma kuruldu: **{text[:100]}**\n"
            f"Sonraki tetikleme: {when}\n"
            f"(Panel: 🔔 Bildirimler · Bildirim gelince Windows toast + "
            f"uygulama içi bildirim)", "backend": "arac"}


def _schedule_reminder_intent(intent: dict):
    """schedule_reminder araç niyetini doğrular ve onay kuyruğuna koyar.

    Otomasyon kullanıcı onayı ister — onaylanınca _approve_pending
    ReminderStore'a yazar.
    """
    global _pending_tools
    text = str(intent.get("text") or intent.get("content") or "").strip()
    if not text:
        return {"reply": "Hatırlatma metni eksik. Örnek: "
                "\"her sabah 08:00 günün özetini gönder\"",
                "backend": "orchestrator"}
    typ = str(intent.get("type") or intent.get("kind") or "daily").lower()
    hm = str(intent.get("time") or intent.get("at") or "09:00")
    if not re.match(r"^\d{1,2}:\d{2}$", hm):
        hm = "09:00"
    sched: dict = {"type": typ, "time": hm}

    if typ in ("briefing", "ozet"):
        sched = {"type": "daily", "time": hm, "briefing": True}
    elif typ in ("hava", "weather"):
        sched = {"type": "daily", "time": hm, "weather": True}
    elif typ == "once":
        sched["date"] = str(intent.get("date") or "")
        if not re.match(r"^\d{4}-\d{2}-\d{2}", sched["date"]):
            return {"reply": "Tek seferlik hatırlatma için YYYY-MM-DD "
                    "tarih gerekli (date alanı).", "backend": "orchestrator"}
    elif typ == "weekly":
        raw = intent.get("days") or intent.get("weekday") or ""
        days = []
        if isinstance(raw, list):
            for d in raw:
                try:
                    days.append(int(d))
                except (TypeError, ValueError):
                    pass
        elif isinstance(raw, str):
            low = raw.lower()
            for name, idx in _WEEKDAY_TR.items():
                if name in low:
                    days.append(idx)
            if "hafta içi" in low or "hafta ici" in low:
                days = list(range(5))
            if "hafta sonu" in low:
                days = [5, 6]
            if "her gün" in low:
                days = list(range(7))
        if not days:
            return {"reply": "Haftalık hatırlatma için gün gerekli "
                    "(days: [0-6] veya 'pazartesi' gibi).",
                    "backend": "orchestrator"}
        sched["days"] = sorted(set(days))
    elif typ == "yearly":
        try:
            sched["month"] = int(intent.get("month"))
            sched["day"] = int(intent.get("day"))
        except (TypeError, ValueError):
            return {"reply": "Yıllık hatırlatma için month ve day "
                    "sayıları gerekli.", "backend": "orchestrator"}
    elif typ == "special":
        key = _norm_special(str(intent.get("special") or ""))
        if not key:
            avail = ", ".join(sorted(special_names())[:8])
            return {"reply": f"Bilinmeyen özel gün. Örnekler: {avail} …",
                    "backend": "orchestrator"}
        sched["special"] = key
        sched["label"] = special_label(key)
    elif typ == "daily":
        pass
    elif typ == "video":
        sched["type"] = "daily"
        sched["action"] = "video"
        sched["prompt"] = str(intent.get("prompt") or text)[:400]
    elif typ in ("agent", "gorev", "task"):
        # Zamanlanmış ajan görevi — vadesinde metin chat pipeline'ından
        # geçer, sonuç bildirim olarak düşer.
        sched["action"] = "agent"
        sched["prompt"] = text[:400]
        if intent.get("date"):
            sched["type"] = "once"
            sched["date"] = str(intent["date"])
        elif intent.get("days"):
            sched["type"] = "weekly"
            raw = intent["days"]
            if isinstance(raw, str):
                raw = [d.strip() for d in raw.split(",") if d.strip()]
            try:
                sched["days"] = sorted({int(d) for d in raw})
            except (TypeError, ValueError):
                sched["days"] = [0]
        else:
            sched["type"] = "daily"
    elif typ in ("chain", "zincir", "haftalik-ozet"):
        # çok adımlı haftalık brifing; days verilmediyse Pazartesi
        sched["type"] = "weekly"
        sched["action"] = "chain"
        days = intent.get("days") or []
        if isinstance(days, str):
            days = [d.strip() for d in days.split(",") if d.strip()]
        try:
            sched["days"] = sorted({int(d) for d in days}) or [0]
        except (TypeError, ValueError):
            sched["days"] = [0]
    else:
        return {"reply": f"Bilinmeyen zamanlama türü: {typ}. "
                "Geçerli: once, daily, weekly, yearly, special, briefing, "
                "video, chain, agent.",
                "backend": "orchestrator"}

    spec = {"text": text[:300], "schedule": sched}
    # Doğrulama: next_fire hesaplanabiliyor mu?
    probe = reminders.add(text, sched)
    nf = reminders.next_fire(probe)
    reminders.remove(probe["id"])
    when = nf.strftime("%d.%m.%Y %H:%M") if nf else "(hesaplanamadı)"

    _pending_tools.append({"kind": "reminder", "spec": spec,
                           "_ts": time.time()})
    _pending_save()
    return {"reply": (f"⏰ Otomasyon önerisi — onayınızı bekliyor:\n"
                      f"• Metin: {text[:120]}\n"
                      f"• Tür: {typ} · Saat: {hm}\n"
                      f"• Sonraki tetikleme: {when}\n\n"
                      f"Onaylamak için **Onayla** butonuna basın veya "
                      f"`/onay` yazın; vazgeçmek için **Vazgeç** / "
                      f"`/reddet`."),
            "backend": "orchestrator",
            "pending_count": len(_pending_tools)}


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
    # Ön tarama: hiçbiri niyete çevrilemiyorsa bu plan değil,
    # normal sohbete bırak ("önce kahvaltı sonra işe git" gibi)
    parsed = [(st, rule_intent(st)) for st in steps]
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
            res = _chat_impl(sub)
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


def _mcp_text(res: dict) -> str:
    """MCP tools/call sonucunu okunabilir metne çevirir."""
    result = res.get("result") or {}
    content = result.get("content") or []
    parts = []
    for c in content:
        if isinstance(c, dict) and c.get("type") == "text":
            parts.append(str(c.get("text", "")))
        elif isinstance(c, dict):
            parts.append(json.dumps(c, ensure_ascii=False)[:2000])
    if result.get("isError"):
        return "MCP hata: " + ("\n".join(parts) or "bilinmeyen")
    return "\n".join(parts) or json.dumps(result, ensure_ascii=False)[:2000]


def _mcp_invoke(name: str, arguments: dict | None,
                approved: bool) -> "ToolResult":
    """mcp:<sunucu>:<araç> çağrısını politika kapısından geçirip çalıştırır."""
    from jarviscore.core.tools import ToolResult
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
    from jarviscore.core.tools import ToolResult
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


def _dispatch_intent(intent: dict, project_id: str | None = None):
    """Orkestratör/kural niyetini çalıştırılabilir sonuca çevirir."""
    global _pending_tools
    tool = intent.get("tool")

    if tool == "schedule_reminder":
        return _schedule_reminder_intent(intent)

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

    if tool == "autonomy_status":
        # Aktif otonomi envanteri — deterministik, model halüsinasyonu yok
        try:
            rems = reminders.list()
            agent_rems = [r for r in rems
                          if (r.get("schedule") or {}).get("action") == "agent"]
            daily = [r for r in rems
                     if (r.get("schedule") or {}).get("type") == "daily"]
            watches = _watchfolders.list_watches()
            bdays = int(settings.get("system", "backup_interval_days", 0)
                        or 0)
            packs = len(skillpacks.list_packs())
            pend = len(_pending_tools)
            lines = [
                "**Otonomi Durumu**\n",
                f"- 🤖 Zamanlanmış ajan görevleri: **{len(agent_rems)}**"
                + ("" if agent_rems else " — `/hatirlat <metin> | "
                   "gorev/gunluk <saat>` ile kurulur"),
                f"- 📅 Günlük hatırlatmalar: **{len(daily)}**",
                f"- 📁 İzlenen klasörler: **{len(watches)}**"
                + ("" if watches else " — `/api/watch` ile eklenir"),
                f"- 💾 Otomatik yedekleme: **{'açık (' + str(bdays) + ' günde bir)' if bdays else 'kapalı'}**",
                f"- 📦 Skill paketleri: **{packs}**",
                f"- 🛡 Bekleyen onay: **{pend}**",
                "\n**Eklenebilecekler:** periyodik ajan raporu "
                "(`/hatirlat ... | agent`), klasör izleme + kod taraması, "
                "otomatik yedekleme (Ayarlar → Sistem), skill paketleri "
                "(Yetenekler paneli). Onay gerektiren işler her zaman "
                "senin onayından geçer — tam otonomi bilinçli olarak "
                "kapalı.",
            ]
            return {"reply": "\n".join(lines), "backend": "orchestrator"}
        except Exception as e:
            return {"reply": f"Otonomi durumu okunamadı: {e}",
                    "backend": "orchestrator"}

    if tool == "model_status":
        return _model_status_reply()

    if tool == "settings_info":
        m = settings.all().get("models", {})
        u = settings.all().get("ui", {})
        return {"reply":
                "**Bağlam (context) limitin:** "
                f"`{m.get('ctx_size', 8192)}` token — Ayarlar → Modeller → "
                "Bağlam boyutu'ndan değiştirilir (değişiklik sonraki model "
                "yüklemesinde geçerli).\n\n"
                "**Yanıt süresi:** her yanıtın altında `mod · backend · "
                "süre · ctx %` olarak görünür (örn. `30sn · ctx %1`).\n\n"
                f"**Yetki modu:** {settings.get('policy','mode','kisitli')} "
                f"· **Tema:** {u.get('theme','dark')}",
                "backend": "orchestrator"}

    if tool == "model_suggest":
        recs = [m for m in models.all() if m.enabled]
        sug = []
        for m in recs:
            tag = []
            if getattr(m, "mmproj", None):
                tag.append("görsel")
            if "coder" in (m.id or "") or "code" in (m.id or ""):
                tag.append("kod")
            if "vl" in (m.id or ""):
                tag.append("görsel")
            if not tag:
                tag = ["genel"]
            sug.append(f"- **{m.name or m.id}** (`{m.id}`) — {', '.join(tag)}")
        return {"reply": "**Model önerisi** (işe göre seçim senin onayında):\n\n"
                + "\n".join(sug or ["- Kayıtlı model yok"])
                + "\n\nDeğiştirmek için: `modeli X yap` ya da Ayarlar → Modeller.",
                "backend": "orchestrator"}

    if tool == "switch_model":
        return _switch_model(intent.get("model", ""))

    if tool == "list_models":
        return _list_models_reply()

    if tool == "tts":
        text = (intent.get("text") or "").strip()
        if not text:
            return {"reply": "Söylenecek metin boş.", "backend": "medya"}
        out = str(Path(r"E:\JarvisCoreModels\out")
                  / f"tts_{int(time.time())}.wav")
        res = media.synthesize(text, out_path=out, voice=_tts_voice())
        journal.append("media", f"TTS (doğal dil): {len(text)} krk",
                       data={"ok": res.get("ok")})
        if not res.get("ok"):
            return {"reply": f"Ses sentezi başarısız: {res.get('error')}",
                    "backend": "medya"}
        return {"reply": f"🔊 `{res.get('path')}`", "backend": "medya",
                "artifacts": [{"type": "audio", "path": res.get("path")}]}

    if tool == "stt":
        path = intent.get("path") or ""
        if not Path(path).exists():
            return {"reply": f"Dosya bulunamadı: `{path}`", "backend": "medya"}
        res = media.transcribe(path, language=_stt_lang())
        journal.append("media", f"STT (doğal dil): {Path(path).name}",
                       data={"ok": res.get("ok")})
        if not res.get("ok"):
            return {"reply": f"Transkripsiyon başarısız: {res.get('error')}",
                    "backend": "medya"}
        return {"reply": f"🎙️ {res.get('text','')}", "backend": "medya"}

    if tool == "video":
        prompt = (intent.get("prompt") or "").strip()
        if not prompt:
            return {"reply": "Video prompt'u boş.", "backend": "medya"}
        if not (media.status().get("video") or {}).get("ready"):
            return {"reply": "Video modeli henüz hazır değil "
                             "(Wan2.2 iniyor).", "backend": "medya"}
        gate = _gpu_busy_reply(force=bool(intent.get("force")))
        if gate:
            return gate
        res = media.generate_video(prompt)
        if not res.get("ok"):
            return {"reply": f"Video başlatılamadı: {res.get('error')}",
                    "backend": "medya"}
        journal.append("media", f"Video (doğal dil): {prompt[:80]}",
                       data={"job_id": res.get("job_id")})
        return {"reply": f"🎬 Video işi `{res.get('job_id')}` — durum: "
                         f"`/api/media/video/{res.get('job_id')}`",
                "backend": "medya",
                "artifacts": [{"type": "video_job",
                               "job_id": res.get("job_id")}]}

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
            _pending_tools.append(
                {"tool": body.tool, "arguments": body.arguments,
                 "_ts": time.time()})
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

    if tool in _TOOL_MAP:
        kw = {k: v for k, v in intent.items() if k in
              ("path", "content", "command", "pattern", "cwd", "url",
               "approved", "old", "new", "replace_all", "sub", "extra",
               "query", "edits", "code", "file_glob", "patch",
               "arguments")}
        body = ToolCallIn(tool=tool, **kw)
        result = _TOOL_MAP[tool](tools, body)
        reply_txt = _format_tool_result(result)
        if result.data.get("pending_approval"):
            _pending_tools.append({k: v for k, v in kw.items()
                                   if v is not None})
            _pending_tools[-1]["_ts"] = time.time()
            _pending_tools[-1]["tool"] = tool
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


def _sources_from_result(result) -> list[dict]:
    """Araç sonucundan kaynak kartları üretir (web_search/fetch_url)."""
    d = result.data
    if not result.ok:
        return []
    if result.tool == "web_search":
        return [{"title": r.get("title", ""), "url": r.get("url", ""),
                 "snippet": r.get("snippet", "")}
                for r in d.get("results", [])[:8] if r.get("url")]
    if result.tool == "fetch_url":
        content = (d.get("content") or "").strip()
        snippet = content[:400]
        return [{"title": d.get("title") or d.get("url", ""),
                 "url": d.get("url", ""), "snippet": snippet}]
    return []


def _format_tool_result_raw(result) -> str:
    d = result.data
    if d.get("pending_approval"):
        return (f"⚠ Onay gerekiyor ({d.get('risk', '?')} risk"
                f"{', ' + d['location_class'] if d.get('location_class') else ''}): "
                f"{d.get('reason', '')}\nOnaylamak için `/onay`, vazgeçmek için `/reddet` yazın.")
    if not result.ok:
        return f"İşlem başarısız: {d.get('error', 'bilinmeyen hata')}"
    if result.tool == "read_file":
        return f"📄 {d['path']} ({d['size']} bayt):\n\n{d['content'][:6000]}"
    if result.tool == "list_dir":
        lines = [f"{'📁' if e['type']=='dir' else '📄'} {e['name']}"
                 + (f" ({e['size']} B)" if e['size'] is not None else "")
                 for e in d["entries"]]
        return f"📂 {d['path']}\n" + "\n".join(lines[:200])
    if result.tool == "edit_file":
        diff = d.get("diff", "")
        return (f"✏️ Düzenlendi: {d['path']} ({d.get('replaced',1)} değişiklik)\n"
                + (f"```diff\n{diff[:3000]}\n```" if diff else ""))
    if result.tool == "create_dir":
        return (f"📁 Klasör hazır: `{d['path']}`"
                + (" (zaten vardı)" if d.get("existed") else ""))
    if result.tool == "delete_path":
        return (f"🗑 Silindi: `{d['path']}` ({d.get('kind','?')})")
    if result.tool == "write_file":
        diff = d.get("diff", "")
        return (f"✅ Yazıldı: {d['path']} ({d['bytes']} bayt, "
                f"{'güncelleme' if d['existed'] else 'yeni dosya'})\n"
                + (f"```diff\n{diff[:3000]}\n```" if diff else ""))
    if result.tool == "run_command":
        return (f"$ {d['command']}\n[çıkış kodu: {d['returncode']}]\n"
                f"```\n{d['output'][:4000]}\n```")
    if result.tool == "search_files":
        return (f"🔍 {d['root']} içinde '{d['pattern']}' → {len(d['matches'])} eşleşme:\n"
                + "\n".join(d["matches"][:100]))
    if result.tool == "multi_edit":
        diff = d.get("diff", "")
        return (f"✏️ {d.get('applied',0)} değişiklik uygulandı: {d['path']}\n"
                + (f"```diff\n{diff[:3000]}\n```" if diff else ""))
    if result.tool == "grep_code":
        rows = "\n".join(f"- `{m['file']}:{m['line']}` {m['text']}"
                        for m in d.get("matches", [])[:60])
        return (f"🔎 /{d.get('pattern','')}/ → {len(d.get('matches',[]))} eşleşme\n\n{rows}")
    if result.tool == "apply_patch":
        diffs = d.get("diffs") or {}
        body = "".join(f"```diff\n{v}\n```\n" for v in diffs.values())
        return (f"🩹 Yama uygulandı: {len(d.get('files', []))} dosya\n"
                + body[:3500])
    if result.tool == "python_exec":
        return (f"🐍 python (çıkış {d.get('returncode')}):\n"
                f"```\n{d.get('output','')[:4000]}\n```")
    if result.tool == "git":
        return (f"🌿 git {d.get('sub','?')} @ {d.get('repo','?')}\n"
                f"```\n{d.get('output','')[:4000]}\n```")
    if result.tool == "web_search":
        rows = "\n".join(f"- [{r['title']}]({r['url']})"
                        for r in d.get("results", []))
        return f"🔎 \"{d.get('query','')}\" → {len(d.get('results',[]))} sonuç:\n\n{rows}"
    if result.tool == "fetch_url":
        head = f"🌐 {d.get('title') or d['url']}\n{d['url']}\n\n"
        return head + d["content"][:6000] + (
            "\n\n…(kısaltıldı)" if d.get("truncated") else "")
    if result.tool == "browser_observe":
        els = d.get("elements") or []
        el_txt = "\n".join(f"- {e}" for e in els[:40])
        return (f"🖥 {d.get('title') or d['url']}\n{d['url']}\n\n"
                f"{d.get('text','')[:4000]}"
                + (f"\n\n…(kısaltıldı)" if d.get("text_truncated") else "")
                + (f"\n\nEtkin elementler ({len(els)}):\n{el_txt}"
                   if els else ""))
    return "Tamam."


def _verify_python(path: str) -> str | None:
    """Doğrulama kancası — .py dosyasını AST ile parse eder.

    Sözdizimi hatası varsa kısa açıklama döner, yoksa None.
    Çalıştırma yok — salt statik kontrol.
    """
    try:
        src = Path(path).read_text(encoding="utf-8", errors="replace")
        ast.parse(src)
        return None
    except SyntaxError as e:
        return f"satır {e.lineno}: {e.msg}"
    except OSError:
        return None


def _format_tool_result(result) -> str:
    """Araç sonucunu metne çevirir + secret kalıplarını maskeler."""
    from jarviscore.core.redact import mask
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
    code_hit = bool(re.search(
        r"\b(kod|code|python|javascript|typescript|hata|debug|bug|sql|"
        r"regex|fonksiyon|class|api|script|program|yazilim|yazılım|"
        r"refactor|mimari|architecture|optimize|performans)\b", low))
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
        from jarviscore.core.routing import routing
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
            _la = _load_args(cand.path)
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


def _est_tokens(messages: list[dict]) -> int:
    """Kaba token tahmini (~3 karakter/token — Türkçe için güvenli)."""
    return sum(len(str(m.get("content", ""))) for m in messages) // 3


_RULES_CACHE: dict[str, tuple[float, str]] = {}


def _project_rules(root: str | None, max_chars: int = 3000) -> str:
    """Proje kökündeki AGENTS.md'yi okur (mtime önbellekli).

    Modelin proje bazlı kuralları (isimlendirme, yasaklar, yapı)
    her turda görmesi için sistem bağlamına enjekte edilir.
    """
    if not root:
        return ""
    f = Path(root) / "AGENTS.md"
    try:
        mt = f.stat().st_mtime
    except OSError:
        return ""
    hit = _RULES_CACHE.get(str(f))
    if hit and hit[0] == mt:
        return hit[1]
    try:
        text = f.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    text = text[:max_chars]
    _RULES_CACHE[str(f)] = (mt, text)
    return text


def _compress_history(history: list[dict[str, str]],
                      keep_last: int = 8,
                      summary_len: int = 800
                      ) -> tuple[list[dict[str, str]], str]:
    """Bağlam dolmak üzereyse eski turları düşürüp özet metni üretir.

    Kademeli: hafif geçişte keep_last=8 / 800kr özet; agresif geçişte
    keep_last=2 / 300kr — context rebuild'in JarvisCore uyarlaması.
    """
    if len(history) <= keep_last * 2:
        return history, ""
    old, recent = history[:-keep_last * 2], history[-keep_last * 2:]
    parts = []
    for m in old:
        c = str(m.get("content", "")).strip().replace("\n", " ")
        if c:
            parts.append(f"{m['role']}: {c[:120]}")
    # Agresif modda daha az tur özete girer
    take = 6 if keep_last >= 8 else 3
    summary = "Önceki konuşma özeti: " + " | ".join(parts[-take:])
    return recent, summary[:summary_len]


def _resolve_conv_id(body) -> str | None:
    """İstek için kullanılacak conversation id'sini döner.

    - Geçerli id verilmişse onu döner.
    - Yoksa varsayılan konuşmayı döner (yoksa oluşturur) — id'siz
      sohbet mesajları tek konuşmada toplanır, her mesaj ayrı
      konuşma açmaz.
    """
    global _DEFAULT_CONV_ID
    if body.conversation_id and conversations.get(body.conversation_id):
        return body.conversation_id
    # Proje başına (ve projesiz için) tek varsayılan konuşma — her
    # mesaj ayrı konuşma açmasın, projeler birbirine karışmasın.
    key = body.project_id or ""
    cached = _DEFAULT_CONV_ID.get(key)
    if cached and conversations.get(cached):
        return cached
    c = conversations.create(project_id=body.project_id)
    _DEFAULT_CONV_ID[key] = c["id"]
    return c["id"]


def _chat_impl(body: ChatIn, on_delta=None):
    """Sohbet akışı: model sunucusu çalışıyorsa ona iletir, değilse
    politika-farkında kural tabanlı yanıt verir.

    on_delta verilirse model içerik deltaları çağrı anında iletilir
    (SSE akışı için)."""
    t0 = time.perf_counter()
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

    # Slash-komutları araç katmanına gider (model çağrılmaz)
    tool_out = _tool_reply(body.message, body.project_id)
    if tool_out is not None:
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id, "backend": "arac"})
        return {**tool_out, "llm": False, "mode": engine.mode.value}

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
        out = _dispatch_intent(intent, body.project_id)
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
            if c.startswith("Kullanıcı:") and "\nJarvisCore:" in c:
                u, a = c.split("\nJarvisCore:", 1)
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
        ctx_limit = int(settings.get("models", "ctx_size", 8192))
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

    collected_sources: list[dict] = []
    used_tools: list[str] = []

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
            res = _dispatch_intent(tc, body.project_id)
            for s in res.get("sources") or []:
                if s.get("url") and all(
                        x.get("url") != s["url"] for x in collected_sources):
                    collected_sources.append(s)
            return res["reply"]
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
        "- Arayüz: JarvisCore sohbet paneli (tarayıcı); "
        "masaüstü PySide6 uygulaması geliştirme aşamasında.",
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
        rt_lines.append("- Sen bu model üzerinde çalışan Jarvis "
                        "asistanısın; 'model kim' sorusuna yukarıdaki "
                        "model adını söyle.")
    else:
        rt_lines.append("- Aktif model yok — sohbet için model "
                        "seçilmeli.")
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

    # Ajan tur ilerlemesini durum satırına yansıt (tüm backend'lerde ortak)
    _llm_label = {"name": "model"}
    _llm_meta = {"reasoning": ""}

    def _agent_event(ev):
        if ev["type"] == "llm":
            _activity("llm", f"Model düşünüyor: {_llm_label['name']} "
                             f"(tur {ev['round']}/{ev['max_rounds']})")

    # 1) Etkin gguf modeli → llama.cpp (gerekirse ihtiyaç halinde yükle)
    t_load_ms = 0
    vision_note = ""
    if active is not None and active.backend == "gguf":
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
                return {"reply": f"'{active.name}' görsel desteklemiyor "
                                 "(mmproj dosyası yok) ve envanterde "
                                 "vision destekli başka model yok. "
                                 "Qwen3-VL veya Gemma-3 indirin/seçin.",
                        "backend": "llama.cpp",
                        "llm": False, "mode": engine.mode.value}
        fit_warn = _model_fit_warning(active)
        if fit_warn:
            return {"reply": f"Model yüklenemedi: {fit_warn}",
                    "llm": False, "mode": engine.mode.value,
                    "backend": "llama.cpp-hata"}
        _llm_label["name"] = active.name

        def _llm_call(msgs):
            _activity("llm", f"Model düşünüyor: {active.name}")
            try:
                if on_delta is not None:
                    parts = []
                    for ch in llm.chat_stream(msgs):
                        if ch.startswith("\x00THINK\x00"):
                            _llm_meta["reasoning"] += ch[8:]
                            continue
                        parts.append(ch)
                        on_delta(ch)
                    return "".join(parts)
                r = llm.chat(msgs)
                _llm_meta["reasoning"] = r.get("reasoning", "")
                return r["reply"] if r["ok"] else f"Model hatası: {r['error']}"
            finally:
                _activity_done("llm")

        def _run_gguf(model_rec):
            """Bir GGUF modelini yükle + ajan döngüsünü çalıştır."""
            nonlocal active
            active = model_rec
            _llm_label["name"] = model_rec.name
            _activity("model", f"Model yükleniyor: {model_rec.name} "
                               "(~birkaç dakika sürebilir)")
            t_ens = time.perf_counter()
            _la = _load_args(model_rec.path)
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
            ag = run_agent(messages, _llm_call, _dispatch_text,
                           max_rounds=_rounds, on_event=_agent_event)
            ag["load_ms"] = load_ms
            return ag

        agent = _run_gguf(active)
        t_load_ms = agent.get("load_ms", 0)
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
                agent2 = _run_gguf(esc_to)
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
        reply, used = agent["reply"], f"llama.cpp:{active.name}"
        if agent.get("tool_calls"):
            used += f"+{agent['tool_calls']}arac"
        if escalated:
            used += f" ⤴esk:{escalated}"
        # ikinci göz için akışsız çağrı (stream'u tekrar tetikleme)
        _review_call = lambda msgs: (
            lambda r: r["reply"] if r.get("ok")
            else f"Model hatası: {r.get('error')}")(llm.chat(msgs))
    # 2) Etkin ollama modeli (eski backend — geriye dönük uyumluluk)
    elif active is not None and active.backend == "ollama":
        if not ost["reachable"]:
            started = ollama.ensure_running()
            if not started.get("ok"):
                return {"reply": f"Ollama başlatılamadı: {started.get('error')}",
                        "llm": False, "mode": engine.mode.value}
        model_name = body.model or _ollama_model_name(active)
        _llm_label["name"] = model_name

        def _ollama_call(msgs):
            r = ollama.chat(model_name, msgs)
            if "error" in r:
                return f"Model hatası: {r['error']}"
            return r.get("message", {}).get("content", "(boş yanıt)")

        agent = run_agent(messages, _ollama_call, _dispatch_text,
                          max_rounds=_rounds, on_event=_agent_event)
        reply, used = agent["reply"], f"ollama:{model_name}"
        if agent.get("tool_calls"):
            used += f"+{agent['tool_calls']}arac"
        _review_call = lambda msgs: ollama.chat(
            model_name, msgs).get("message", {}).get("content", "")
    # 3) Zaten çalışan harici llama-server varsa onu kullan
    elif st["reachable"]:
        def _llm_call(msgs):
            r = llm.chat(msgs)
            return r["reply"] if r["ok"] else f"Model hatası: {r['error']}"
        agent = run_agent(messages, _llm_call, _dispatch_text,
                          max_rounds=_rounds, on_event=_agent_event)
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
    try:
        if (_review_call is not None
                and settings.get("chat", "review_pass", False)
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
                               "İkinci göz turu yanıtı düzeltti")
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

    # İddia doğrulama (Faz 16): yanıtın işlem iddialarını bu turda
    # gerçekten çalışan araçlarla çapraz kontrol et; şüphede şeffaf
    # uyarı notu düş ve journal'a kaydet.
    try:
        _vtools = (agent.get("tools") if "agent" in locals() else None) \
            or used_tools
        _vouts = (agent.get("tool_outputs")
                  if "agent" in locals() else None)
        _vwarns = verify_claims(reply, _vtools, base_dir=proj_root,
                                tool_outputs=_vouts)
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
        from jarviscore.core import skills as _skills
        new_skill = _skills.observe(body.message, used_tools)
        if new_skill:
            journal.append(
                "system",
                f"Skill adayı: {new_skill['id']} ({len(new_skill['tools'])} araç, "
                f"{new_skill['hits']} tekrar)",
                data={"skill_id": new_skill["id"]})
    except Exception:
        pass

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    ctx_used = _est_tokens(messages)
    ctx_limit = int(settings.get("models", "ctx_size", 8192))
    eff_mode = req_mode.value if req_mode else engine.mode.value
    # Checkpoint: ajan araç turu limitine çarptıysa/erken kapandıysa
    # görevi işaretle — "devam et" ile resume edilir.
    _ckpt = bool("agent" in locals() and agent
                 and (agent.get("limit_reached")
                      or agent.get("final") is False))
    return {"reply": reply, "llm": llm.status()["reachable"]
            or used.startswith(("llama.cpp", "ollama")),
            "mode": eff_mode, "backend": used,
            "model": active.name if active else None,
            "routed_from": routed_from,
            "elapsed_ms": elapsed_ms,
            "ctx_used": ctx_used, "ctx_limit": ctx_limit,
            "sources": collected_sources[:12],
            "thinking": thinking[:4000] if thinking else "",
            "load_ms": t_load_ms,
            "tools": agent.get("tools") if "agent" in locals() else None,
            "checkpoint": _ckpt,
            "checkpoint_task": body.message[:160] if _ckpt else None}


def _req_mode_token(body: ChatIn):
    """body.mode → REQUEST_MODE contextvar token'ı (yoksa None).

    İstek-bazlı yetki modu: global motor modu değişmez; yalnızca bu
    isteğin araç kapıları override'ı görür.finally'de reset şart.
    """
    if not body.mode:
        return None
    try:
        m = _mode_enum(body.mode)
    except ValueError:
        raise HTTPException(400, f"Geçersiz mod: {body.mode}")
    return _tools_mod.REQUEST_MODE.set(m)


def _persist_chat(body: ChatIn, res: dict) -> dict:
    """Her sohbet turunu (model veya deterministik) konuşma arşivine,
    FTS'e ve proje hafızasına yazar; conversation_id'yi sonuca ekler."""
    try:
        conv_id = res.get("conversation_id") or _resolve_conv_id(body)
        res["conversation_id"] = conv_id
        conversations.append(conv_id, "user", body.message)
        srcs = (res.get("sources") or [])[:12]
        _meta = {"sources": srcs} if srcs else {}
        if res.get("checkpoint_task"):
            _meta["checkpoint"] = res["checkpoint_task"]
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
        if body.project_id:
            memory.remember(
                body.project_id, "note",
                f"Kullanıcı: {body.message}\n"
                f"JarvisCore: {(res.get('reply') or '')[:500]}",
                source="chat")
    except Exception:
        pass
    return res


@app.post("/api/chat")
def chat(body: ChatIn):
    tok = _req_mode_token(body)
    try:
        return _persist_chat(body, _chat_impl(body))
    finally:
        if tok is not None:
            _tools_mod.REQUEST_MODE.reset(tok)


@app.post("/api/chat/stream")
def chat_stream(body: ChatIn):
    """Aynı sohbet akışı; model çıktısı SSE `data:` JSON satırlarıyla akar.

    Her satır {"delta": "..."} veya {"done": true, "payload": {...}}
    içerir. Ajan turu/araç çağrıları şeffaf çalışır; istemci delta'ları
    canlı gösterir, done geldiğinde tam yanıtı yeniden işler.
    """
    q: queue.Queue = queue.Queue()

    def emit(obj):
        q.put(json.dumps(obj, ensure_ascii=False))

    emit({"start": True})

    def worker():
        tok = _req_mode_token(body)
        try:
            res = _chat_impl(body, on_delta=lambda c: emit({"delta": c}))
            emit({"done": True,
                  "payload": _persist_chat(body, res)})
        except Exception as e:  # noqa: BLE001 — akış sınırı: hatayı yanıta çevir
            emit({"done": True, "payload": {
                "reply": f"Sunucu hatası: {e}", "llm": False,
                "mode": engine.mode.value, "backend": "hata"}})
        finally:
            if tok is not None:
                _tools_mod.REQUEST_MODE.reset(tok)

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


class TeamIn(BaseModel):
    task: str
    project_id: str | None = None
    conversation_id: str | None = None
    roles: list[str] | None = None      # opsiyonel rol filtresi
    preset: str | None = None           # "debate" → taraf/taraf/hakem


TEAM_ROLES = [
    ("Mimar", "Görevi analiz et; dosya/dizin ve adım planını net çıkar. "
     "Bu turda yalnızca plan üret, uygulama yapma."),
    ("Uygulayıcı", "Mimarın planını uygula: dosya yaz/düzenle, araçları "
     "kullan, gerekiyorsa komut çalıştır. Sonucu kısa özetle."),
    ("Eleştirmen", "Uygulayıcının çıktısını eleştir: hata, eksik, risk ve "
     "iyileştirme önerilerini belirt; kritik düzeltmeleri uygula ve "
     "kullanıcıya net final özet ver."),
]

DEBATE_ROLES = [
    ("Taraf A", "Görevi kendi perspektifinden en güçlü şekilde savun ve "
     "uygula: somut argümanlar, adımlar, varsa araçlarla icra. "
     "Karşı görüşlere yer bırakma."),
    ("Taraf B", "Taraf A'nın çıktısını gör; onun yaklaşımını çürütmeye "
     "çalış: zayıf noktaları göster, alternatif çözüm öner ve gerekirse "
     "kendi çözümünü uygula. Saygılı ama sert eleştir."),
    ("Hakem", "Taraf A ve B'nin argümanlarını tarafsız değerlendir; "
     "en güçlü noktaları sentezle, kullanıcının karar vermesi "
     "gerekenleri net listele ve önerilen final yaklaşımı ver."),
]


def _run_team(body: TeamIn, on_event=None) -> dict:
    """Ekip orkestrasyonu — on_event verilirse pass/delta olayları
    yayınlanır (SSE için)."""
    task = (body.task or "").strip()
    if not task:
        raise HTTPException(400, "task gerekli")
    custom = []
    if (body.preset or "").lower() != "debate":
        for r in settings.get("ekip", "roles", []) or []:
            if isinstance(r, dict) and r.get("ad") and r.get("yonerge"):
                custom.append((str(r["ad"]), str(r["yonerge"])))
            elif isinstance(r, str) and "|" in r:
                ad, _, yd = r.partition("|")
                if ad.strip() and yd.strip():
                    custom.append((ad.strip(), yd.strip()))
    roles = list(DEBATE_ROLES if (body.preset or "").lower() == "debate"
                 else (custom or TEAM_ROLES))
    if body.roles:
        allowed = {n.lower(): (n, d) for n, d in roles}
        picked = [allowed[x.strip().lower()] for x in body.roles
                  if x.strip().lower() in allowed]
        if picked:
            roles = picked[:4]
    conv_id = body.conversation_id or _resolve_conv_id(
        ChatIn(message=task, project_id=body.project_id))
    passes: list[dict] = []
    ctx = ""
    tok = _req_mode_token(ChatIn(message=task, project_id=body.project_id))
    try:
        for i, (name, directive) in enumerate(roles):
            if on_event:
                on_event({"type": "pass", "role": name,
                          "i": i + 1, "n": len(roles)})
            prev = (f"\n\nÖnceki rollerin çıktıları:\n{ctx[-4000:]}"
                    if ctx else "")
            msg = (f"[EKİP TURU {i + 1}/{len(roles)} — {name}]\n"
                   f"{directive}\n\nOrtak görev:\n{task}{prev}")
            sub = ChatIn(message=msg, project_id=body.project_id,
                         conversation_id=conv_id)

            def _delta(ch, _n=name):
                if on_event:
                    on_event({"type": "delta", "role": _n, "text": ch})

            res = _chat_impl(sub, on_delta=_delta)
            _persist_chat(sub, res)
            reply = res.get("reply") or "(boş yanıt)"
            tools_used = res.get("tools") or []
            if tools_used and on_event:
                on_event({"type": "tools", "role": name,
                          "tools": tools_used})
            passes.append({"role": name, "reply": reply[:4000],
                           "used": res.get("used", ""),
                           "tools": tools_used})
            ctx += f"\n### {name}\n{reply[:1500]}\n"
        journal.append(
            "agent", f"Ekip görevi: {task[:80]}",
            data={"roles": [p["role"] for p in passes],
                  "conversation_id": conv_id})
    finally:
        if tok is not None:
            _tools_mod.REQUEST_MODE.reset(tok)
    tag = "⚖ Tartışma" if (body.preset or "").lower() == "debate" \
        else "✅ Ekip"
    summary = (f"{tag} tamamladı — {len(passes)} rol "
               f"({', '.join(p['role'] for p in passes)}). "
               "Tüm turlar sohbete işlendi; son rolün özeti:\n\n")
    card = {"title": f"{tag} Özeti", "badge": f"{len(passes)} rol",
            "rows": [{"k": p["role"],
                      "v": (p.get("used") or "") +
                           (f" · araçlar: {', '.join(p['tools'])}"
                            if p.get("tools") else "")}
                     for p in passes]}
    card_json = json.dumps(card, ensure_ascii=False)
    return {"ok": True, "conversation_id": conv_id, "passes": passes,
            "reply": summary + (passes[-1]["reply"] if passes else "")
            + f"\n\n```uicard\n{card_json}\n```",
            "used": "ekip:" + "+".join(p["role"] for p in passes)}


@app.post("/api/team")
def team(body: TeamIn):
    """Çok-ajanlı sıralı işbirliği (swarm-lite): her rol aynı sohbet
    içinde sırayla bir tam ajan turu çalıştırır; çıktılar birikimli
    bağlam olur. Tek model, sıralı — RAM dostu."""
    return _run_team(body)


@app.post("/api/team/stream")
def team_stream(body: TeamIn):
    """Ekip görevini SSE ile akıtır: pass geçişleri + model deltaları.

    Satırlar: {"pass": {...}}, {"delta": "...", "role": "..."},
    {"done": true, "payload": {...}} — chat/stream ile aynı biçim."""
    q: queue.Queue = queue.Queue()

    def emit(obj):
        q.put(json.dumps(obj, ensure_ascii=False))

    emit({"start": True})

    def worker():
        try:
            res = _run_team(body, on_event=emit)
            emit({"done": True, "payload": res})
        except HTTPException as e:
            emit({"done": True, "payload": {
                "reply": f"Ekip hatası: {e.detail}", "ok": False}})
        except Exception as e:  # noqa: BLE001
            emit({"done": True, "payload": {
                "reply": f"Sunucu hatası: {e}", "ok": False}})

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


def _rule_reply(message: str, ctx: str) -> str:
    """Model yokken çalışan kural tabanlı asistan — politika farkında."""
    low = message.lower()
    if any(k in low for k in ("banka", "isbank", "paypal", "kripto", "borsa",
                              "iban", "fatura", "vergi", "muhasebe")):
        return ("Bu istek finansal bir alana işaret ediyor. JarvisCore'un "
                "değiştirilemez kuralı gereği finansal sistemlere erişim, "
                "okuma veya otomasyon kesin olarak yasaktır — hiçbir mod "
                "bunu aşamaz. Başka bir konuda yardımcı olabilirim.")
    if any(k in low for k in ("merhaba", "selam", "hey", "günaydın", "iyi akşam")):
        return (f"Merhaba! Ben JarvisCore.{ctx} Şu an yerel model sunucusu "
                "kapalı; sohbet için llama.cpp tabanlı yerel model "
                "çalıştırmanız gerekir. Model envanterini 'modeller' "
                "bölümünden yönetebilirsiniz.")
    return (f"Anladım.{ctx} Henüz yerel model bağlı değil; bu mesajı "
            "kayıt altına aldım. llama-server çalıştırıldığında tam "
            "yapay zekâ yanıtı alacaksınız. Mode: " + engine.mode.value)


# ---------- projeler ----------

def _projects_health() -> dict[str, dict]:
    """Proje sağlık skoru — journal aktivitesi + görev tamamlama +
    hata oranından 0-100 puan. Tek taramada tüm projeler için."""
    week_ago = time.time() - 7 * 86400
    stats: dict[str, dict] = {}
    for e in journal.tail(30000):
        pid = (e.get("data") or {}).get("project_id")
        if not pid:
            continue
        s = stats.setdefault(pid, {"events": 0, "recent": 0,
                                   "errors": 0, "files": 0})
        s["events"] += 1
        if e.get("ts", 0) > week_ago:
            s["recent"] += 1
        summary = str(e.get("summary", "")).lower()
        if "hata" in summary or "başarısız" in summary \
                or "reddedildi" in summary:
            s["errors"] += 1
        if e.get("kind") == "file_change":
            s["files"] += 1

    out = {}
    for p in workspaces.list_projects():
        pid = p["id"]
        s = stats.get(pid, {"events": 0, "recent": 0, "errors": 0,
                            "files": 0})
        tasks = workspaces.list_tasks(pid)
        done = sum(1 for t in tasks
                   if t.get("status") in ("done", "completed", "tamam"))
        total = len(tasks)

        score = 50
        score += min(30, s["recent"] // 2)          # haftalık aktivite
        score += min(10, s["files"] // 10)          # dosya üretimi
        if total:
            score += round(10 * done / total)        # görev tamamlama
        score -= min(30, s["errors"] * 5)            # hata cezası
        score = max(0, min(100, score))
        level = ("iyi" if score >= 70 else
                 "orta" if score >= 40 else "dikkat")
        out[pid] = {"score": score, "level": level,
                    "activity_7d": s["recent"], "files": s["files"],
                    "errors": s["errors"],
                    "tasks_done": done, "tasks_total": total}
    return out


@app.get("/api/projects")
def list_projects():
    health = _projects_health()
    projs = workspaces.list_projects()
    for p in projs:
        p["health"] = health.get(p["id"])
    return {"projects": projs}


def _create_project(name: str, root_path: str, description: str = "") -> dict:
    """Kayıt + iskelet + başlangıç görevleri. Politika ihlali → HTTPException."""
    root = Path(root_path)
    from jarviscore.policy.locations import classify_location
    from jarviscore.policy.model import LocationClass
    cls, rule = classify_location(str(root))
    if cls == LocationClass.FINANCE:
        raise HTTPException(403, "Finansal konumda proje oluşturulamaz.")
    if cls in (LocationClass.SYSTEM, LocationClass.PLATFORM_CORE):
        raise HTTPException(403, f"Kritik sistem konumunda proje "
                            f"oluşturulamaz ({rule}).")
    project = workspaces.create_project(name, root_path, description=description)
    project["location_class"] = cls.value

    scaffold = scaffold_project(tools, root_path, name, description)
    for title, prio in starter_tasks():
        workspaces.add_task(project["id"], title, priority=prio)

    journal.append("system", f"Proje oluşturuldu: {name}",
                   data={"project_id": project["id"], "root": root_path,
                         "location_class": cls.value, "scaffold": scaffold})
    memory.remember(project["id"], "decision",
                    f"Proje kökü: {root_path} (sınıf: {cls.value})",
                    source="system")
    return {**project, "scaffold": scaffold,
            "starter_tasks": len(starter_tasks())}


@app.post("/api/projects")
def create_project(body: ProjectIn):
    return _create_project(body.name, body.root_path, body.description)


class ProjectPatchIn(BaseModel):
    archived: bool | None = None
    color: str | None = None
    name: str | None = None
    description: str | None = None


@app.patch("/api/projects/{pid}")
def project_patch(pid: str, body: ProjectPatchIn):
    """Proje alanlarını günceller: arşivleme, renk, ad."""
    if not workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    p = workspaces.update_project(pid, **fields)
    journal.append("system", f"Proje güncellendi: {p['name']}",
                   data={"project_id": pid, "fields": list(fields)})
    return {"ok": True, "project": p}


@app.delete("/api/projects/{pid}")
def project_delete(pid: str):
    """Proje kaydını siler — klasör ve dosyalar korunur."""
    p = workspaces.get(pid)
    if not p:
        raise HTTPException(404, "Proje bulunamadı")
    if not workspaces.delete_project(pid):
        raise HTTPException(500, "Silinemedi")
    journal.append("system", f"Proje kaydı silindi: {p['name']} "
                   f"(klasör korundu: {p['root_path']})",
                   data={"project_id": pid})
    return {"ok": True}


@app.get("/api/projects/{pid}/memory")
def project_memory(pid: str):
    if not workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    return {"entries": memory.recall(pid)}


@app.delete("/api/projects/{pid}/memory/{entry_id}")
def project_memory_delete(pid: str, entry_id: str):
    if not workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    if not memory.forget(entry_id):
        raise HTTPException(404, "Kayıt bulunamadı")
    journal.append("system", f"Hafıza kaydı silindi: {entry_id}",
                   data={"project_id": pid})
    return {"ok": True}


# ---------- karantina (üçüncü taraf kod onayı) ----------

class QuarantineIn(BaseModel):
    path: str
    name: str | None = None
    origin: str = ""


@app.get("/api/quarantine")
def quarantine_list():
    return {"items": quarantine.list()}


@app.post("/api/quarantine")
def quarantine_submit(body: QuarantineIn):
    res = quarantine.submit(body.path, name=body.name, origin=body.origin)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error"))
    return res


@app.post("/api/quarantine/{qid}/decision")
def quarantine_decide(qid: str, body: dict):
    approve = bool(body.get("approve"))
    res = quarantine.decide(qid, approve)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error"))
    return res


@app.post("/api/quarantine/upload")
async def quarantine_upload(file: UploadFile):
    """Sürükle-bırak ile gelen dosyayı karantinaya alır (tarama + pending)."""
    import os
    import tempfile
    suffix = Path(file.filename or "blob").suffix
    fd, tmp = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(await file.read())
        res = quarantine.submit(tmp, name=file.filename or "upload",
                                origin="ui-sürükle-bırak")
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if not res.get("ok"):
        raise HTTPException(400, res.get("error"))
    return res


# ---------- görev kuyruğu ----------

@app.get("/api/archive/search")
def archive_search(q: str, limit: int = 20,
                   conversation_id: str | None = None):
    """Tüm sohbet geçmişinde tam metin araması (SQLite FTS5)."""
    return {"items": archive.search(q, limit=limit,
                                    conversation_id=conversation_id),
            "total": archive.count()}


@app.get("/api/archive/semantic")
def archive_semantic(q: str, limit: int = 10,
                     conversation_id: str | None = None):
    """Anlamsal arama — bge-m3 embedding ile benzer mesajlar.

    FTS5'ten farklı olarak aynı kelimeler olmasa bile konuyu yakalar
    ("araba" sorusuna "otomobil" içeren eski mesajı bulabilir).
    """
    from jarviscore.core.embeddings import embedder
    if not embedder.available():
        raise HTTPException(503, "Embedding modeli kurulu değil "
                                 "(bge-m3 GGUF)")
    vecs = embedder.embed([q])
    if not vecs:
        raise HTTPException(503, "Embedding servisi yanıt vermiyor")
    return {"items": archive.semantic_search(
                vecs[0], limit=limit, conversation_id=conversation_id),
            "embedded": archive.embedded_count(),
            "total": archive.count()}


@app.get("/api/capabilities")
def capabilities():
    """Tek listede yetenek envanteri: araçlar, medya, modeller, kuyruk,
    karantina — JARVIS Capabilities sayfasının JarvisCore uyarlaması."""
    tasks = task_queue.list()
    quar = quarantine.list()
    ct = customtools.list_tools()
    return {
        "tools": sorted(_TOOL_MAP.keys()),
        "custom_tools": [{"id": t["id"], "name": t["name"],
                          "enabled": t.get("enabled", True)}
                         for t in ct],
        "slash_commands": ["/yardim", "/konus", "/dinle", "/video",
                           "/checkpoint", "/onay", "/onay-tum", "/reddet",
                           "/oku", "/yaz", "/ls", "/calistir", "/site",
                           "/ara", "/modeller", "/model", "/test",
                           "/pano", "/ekip", "/tartisma", "/araştır"],
        "media": media.status(),
        "models": {"total": len(models.all()),
                   "enabled": len(models.all(enabled_only=True)),
                   "active": (_active_model(prefer_chat=True).name
                              if _active_model(prefer_chat=True) else None)},
        "tasks": {"total": len(tasks),
                  "queued": sum(1 for t in tasks if t["status"] == "queued"),
                  "running": sum(1 for t in tasks if t["status"] == "running"),
                  "interrupted": sum(1 for t in tasks
                                     if t["status"] == "interrupted")},
        "quarantine": {"total": len(quar),
                       "pending": sum(1 for r in quar
                                      if r.get("verdict") == "pending")},
        "policy": {"mode": engine.mode.value,
                   "finance_block": "aktif — istisnasız"},
    }


# ---------- özel araçlar (kullanıcı onaylı komut şablonları) ----------

@app.get("/api/custom-tools")
def custom_tools_list():
    return {"items": customtools.list_tools()}


@app.post("/api/custom-tools")
def custom_tools_add(body: dict):
    res = customtools.add(body.get("name", ""), body.get("command", ""),
                          description=body.get("description", ""))
    if not res.get("ok"):
        raise HTTPException(400, res.get("error"))
    journal.append("system", f"Özel araç eklendi: {res['tool']['name']}",
                   data={"tool_id": res["tool"]["id"]})
    return res


@app.post("/api/custom-tools/{tid}/toggle")
def custom_tools_toggle(tid: str, body: dict):
    t = customtools.set_enabled(tid, bool(body.get("enabled", True)))
    if not t:
        raise HTTPException(404, "Araç yok")
    return {"ok": True, "tool": t}


@app.delete("/api/custom-tools/{tid}")
def custom_tools_delete(tid: str):
    if not customtools.remove(tid):
        raise HTTPException(404, "Araç yok")
    journal.append("system", f"Özel araç silindi: {tid}")
    return {"ok": True}


@app.post("/api/custom-tools/{tid}/run")
def custom_tools_run(tid: str, body: dict):
    """Özel aracı çalıştırır — her zaman policy kapısından geçer."""
    t = customtools.get(tid)
    if not t:
        raise HTTPException(404, "Araç yok")
    if not t.get("enabled"):
        raise HTTPException(400, "Araç devre dışı")
    cmd = customtools.render(t["command"], str(body.get("args", "")))
    res = tools.run_command(cmd, cwd=body.get("cwd"),
                            timeout=int(body.get("timeout", 60)),
                            approved=bool(body.get("approved", False)))
    return res.to_dict()


# ---------- araç keşfi (internetten aday bul → onay → entegre) ----------

@app.post("/api/tools/discover")
def tools_discover(body: dict):
    q = (body.get("query") or "").strip()
    if not q:
        raise HTTPException(400, "query gerekli")
    cands = tooldiscovery.discover(q)
    journal.append("system", f"Araç keşfi: '{q}' → {len(cands)} aday",
                   data={"query": q})
    return {"items": cands, "count": len(cands)}


@app.get("/api/tools/candidates")
def tools_candidates(status: str | None = None):
    return {"items": tooldiscovery.list_candidates(status)}


@app.post("/api/tools/candidates/{cid}/decision")
def tools_candidate_decide(cid: str, body: dict):
    approve = bool(body.get("approve"))
    c = tooldiscovery.decide(cid, approve)
    if not c:
        raise HTTPException(404, "Aday yok")
    journal.append("system",
                   f"Araç adayı {'onaylandı' if approve else 'reddedildi'}: {c['name']}",
                   data={"id": cid, "source": c.get("source")})
    # Onay → gerçek kurulum arka planda başlar; başarıda custom tool
    # kaydı açılır. Reddedilen sadece işaretlenir.
    if approve:
        threading.Thread(target=_install_candidate, args=(dict(c),),
                         daemon=True, name="tool-install").start()
        return {"ok": True, "candidate": c, "installing": True,
                "message": "Kurulum arka planda başladı — bitince "
                           "bildirim gelir."}
    return {"ok": True, "candidate": c}


def _install_candidate(c: dict) -> None:
    """Onaylanan araç adayını gerçekten kurar.

    Stratejiler: PyPI → pipx (yoksa pip --user ile kurulur), GitHub
    Python → pipx git+, Node → npx (kurulum gerektirmez, doğrulanır).
    Başarıda customtools'a ÇALIŞAN komutla kayıt açılır; her adım
    journal + bildirimle raporlanır.
    """
    cid = c.get("id", "?")
    name = c.get("name", "?")
    hint = (c.get("install_hint") or "").lower()
    src = c.get("source", "")
    log: list[str] = []

    def note(msg: str) -> None:
        log.append(msg)
        journal.append("system", f"Kurulum {name}: {msg}",
                       data={"candidate": cid})

    def finish(ok: bool, command: str = "", error: str = "") -> None:
        tail = " | ".join(log[-4:])
        tooldiscovery.patch(cid, installed=ok,
                            install_log="\n".join(log)[-2000:],
                            install_command=command or None)
        if ok:
            res = customtools.add(
                name, command,
                description=(c.get("description") or "")[:200])
            tid = (res.get("tool") or {}).get("id")
            tooldiscovery.patch(cid, custom_tool_id=tid)
            reminders.notify(
                "🧰 Araç kuruldu",
                f"{name} hazır — '{command}' komutu kayıtlı.",
                kind="tool")
            _notify.toast("JarvisCore", f"Araç kuruldu: {name}")
            journal.append("system",
                           f"Araç kurulumu başarılı: {name} → {command}",
                           data={"candidate": cid, "tool_id": tid})
        else:
            reminders.notify(
                "🧰 Araç kurulumu başarısız",
                f"{name}: {error or 'bilinmeyen'}", kind="tool")
            journal.append("system",
                           f"Araç kurulumu başarısız: {name} — "
                           f"{error or tail}", data={"candidate": cid})

    try:
        # --- strateji seç ---
        pkg = name.split("/")[-1].split(".")[0].strip()
        command = ""
        if src == "pypi" or "pipx" in hint or "pip " in hint:
            # pipx'i `python -m pipx` ile çağır — PATH'e gerek yok
            def _pipx_ok() -> bool:
                try:
                    r = subprocess.run(
                        [sys.executable, "-m", "pipx", "--version"],
                        capture_output=True, timeout=30,
                        creationflags=getattr(
                            subprocess, "CREATE_NO_WINDOW", 0))
                    return r.returncode == 0
                except Exception:
                    return False
            if not _pipx_ok():
                note("pipx bulunamadı — pip --user ile kuruluyor")
                r = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "--user",
                     "pipx"], capture_output=True, text=True, timeout=300,
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0))
                if r.returncode != 0 or not _pipx_ok():
                    return finish(False, error="pipx kurulamadı: "
                                     + (r.stderr or "")[-200:])
            if src == "github" and c.get("url"):
                m = re.match(r"https://github\.com/([^/]+/[^/?#]+)",
                             c["url"])
                spec = f"git+{m.group(0)}" if m else pkg
            else:
                spec = pkg
            note(f"pipx install {spec}")
            r = subprocess.run([sys.executable, "-m", "pipx", "install",
                                spec], capture_output=True, text=True,
                               timeout=600,
                               creationflags=getattr(
                                   subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0 and spec != pkg:
                note(f"pipx install {pkg} (PyPI adıyla)")
                r = subprocess.run([sys.executable, "-m", "pipx", "install",
                                    pkg], capture_output=True, text=True,
                                   timeout=600,
                                   creationflags=getattr(
                                       subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0:
                return finish(False, error="pipx install başarısız: "
                                 + ((r.stderr or r.stdout or "")[-200:]))
            command = f"python -m pipx run {pkg} {{args}}"
            # doğrula: pipx run --version dene
            v = subprocess.run([sys.executable, "-m", "pipx", "run", pkg,
                                "--version"],
                               capture_output=True, text=True, timeout=60,
                               creationflags=getattr(
                                   subprocess, "CREATE_NO_WINDOW", 0))
            if v.returncode != 0:
                return finish(False, command=command,
                              error="kuruldu ama --version doğrulaması "
                                    "geçemedi")
            note(f"doğrulandı: {pkg} --version çalışıyor")
        elif "npx" in hint:
            if shutil.which("npx") is None and shutil.which("npm") is None:
                return finish(False, error="Node.js/npx kurulu değil")
            command = f"npx {pkg} {{args}}"
            note("npx komutu hazır (kurulum Node tarafında)")
        else:
            return finish(False, error="Otomatik kurulum desteklenmiyor "
                             "(README'ye manuel bakılmalı)")
        finish(True, command=command)
    except subprocess.TimeoutExpired:
        finish(False, error="kurulum zaman aşımına uğradı")
    except Exception as e:  # noqa: BLE001 — kurulum işçisi sınırı
        finish(False, error=str(e))


@app.get("/api/tools/candidates/{cid}/readme")
def candidate_readme(cid: str):
    """Adayın README önizlemesi (inceleme için)."""
    for c in tooldiscovery.list_candidates():
        if c["id"] == cid:
            return tooldiscovery.fetch_readme(c)
    raise HTTPException(404, "Aday bulunamadı")


@app.delete("/api/tools/candidates/{cid}")
def tools_candidate_remove(cid: str):
    if not tooldiscovery.remove(cid):
        raise HTTPException(404, "Aday yok")
    return {"ok": True}


@app.get("/api/tasks")
def tasks_list(status: str | None = None):
    return {"items": task_queue.list(status=status)}


@app.post("/api/tasks")
def tasks_enqueue(body: dict):
    kind = body.get("kind")
    if not kind:
        raise HTTPException(400, "kind gerekli")
    # Genel türler şu an tüketicisiz — 'queued' kalır ve asla çalışmaz.
    # Yalnızca video (kendi worker'ı var) ve kayıt amaçlı türlere izin.
    if kind not in ("video", "note"):
        raise HTTPException(
            400, f"Desteklenmeyen görev türü: {kind}. "
                 "Şu an yalnızca 'video' arka planda çalışır; "
                 "diğer türler kuyruğa alınıp asla tüketilmezdi.")
    task = task_queue.enqueue(kind, body.get("payload") or {},
                              priority=int(body.get("priority", 5)),
                              depends_on=body.get("depends_on"))
    journal.append("system", f"Görev kuyruğa alındı: {kind}",
                   data={"task_id": task["id"]})
    return task


@app.post("/api/tasks/{tid}/cancel")
def tasks_cancel(tid: str):
    t = task_queue.cancel(tid)
    if not t:
        raise HTTPException(404, "Görev yok")
    return t


@app.get("/api/projects/{pid}/tasks")
def project_tasks(pid: str):
    if not workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    return {"tasks": workspaces.list_tasks(pid)}


@app.post("/api/projects/{pid}/tasks")
def add_project_task(pid: str, body: TaskIn):
    if not workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    task = workspaces.add_task(pid, body.title, description=body.description,
                               priority=body.priority)
    journal.append("system", f"Görev eklendi: {body.title}",
                   data={"project_id": pid, "task_id": task["id"]})
    return task


@app.post("/api/projects/{pid}/tasks/{tid}/status")
def set_task_status(pid: str, tid: str, body: TaskStatusIn):
    if not workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    if not workspaces.set_task_status(pid, tid, body.status):
        raise HTTPException(400, "Geçersiz görev veya durum")
    journal.append("system", f"Görev durumu: {body.status}",
                   data={"project_id": pid, "task_id": tid})
    return {"ok": True}


@app.delete("/api/projects/{pid}/tasks/{tid}")
def delete_task(pid: str, tid: str):
    if not workspaces.get(pid):
        raise HTTPException(404, "Proje bulunamadı")
    if not workspaces.remove_task(pid, tid):
        raise HTTPException(404, "Görev bulunamadı")
    return {"ok": True}


@app.get("/api/projects/{pid}/cockpit")
def project_cockpit(pid: str):
    """Proje kokpiti: özet, görevler, hafıza, dosyalar, ilgili günlük."""
    p = workspaces.get(pid)
    if not p:
        raise HTTPException(404, "Proje bulunamadı")

    tasks = workspaces.list_tasks(pid)
    mem = memory.recall(pid, limit=20)
    # Projeye ait günlük kayıtları (project_id geçenler + son kayıtlar)
    recent = [e for e in journal.tail(300)
              if pid in json.dumps(e, ensure_ascii=False)]

    # Kök klasör içeriği — politika kapısından geçer (okuma sınıfı)
    listing = tools.list_dir(p["root_path"])
    files = listing.data.get("entries", [])[:50] if listing.ok else []

    from jarviscore.policy.locations import classify_location
    loc_cls, loc_rule = classify_location(p["root_path"])

    return {
        "project": p,
        "location": {"class": loc_cls.value, "rule": loc_rule},
        "tasks": {
            "items": tasks,
            "open": sum(1 for t in tasks if t["status"] in ("acik", "suruyor")),
            "done": sum(1 for t in tasks if t["status"] == "tamamlandi"),
        },
        "memory": mem,
        "files": files,
        "journal": recent[-30:],
        "stats": {
            "total_tasks": len(tasks),
            "memory_entries": len(memory.recall(pid, limit=500)),
            "journal_entries": len(recent),
        },
    }


# ---------- günlük ----------

@app.get("/api/journal")
def get_journal(limit: int = 100):
    return {"entries": journal.tail(limit)}


class FeedbackIn(BaseModel):
    text: str
    detail: str = ""


@app.post("/api/feedback")
def feedback(body: FeedbackIn):
    """Mesaj beğen/beğenme geri bildirimi — günlüğe 'feedback' kaydı düşer."""
    journal.append("feedback", body.text[:300],
                   data={"detail": body.detail[:500]})
    return {"ok": True}


# ---------- modeller ----------

@app.get("/api/models")
def list_models():
    return {
        "inventory": [r.to_dict() for r in models.all()],
        "model_roots": MODEL_ROOTS,
        "scanned": [r.to_dict() for r in models.scan_roots(MODEL_ROOTS)],
        "llm": llm.status(),
        "ollama": ollama.status(),
        "active_model": (_active_model(prefer_chat=True).name
                         if _active_model(prefer_chat=True) else None),
        "hardware": HardwareProbe.report(),
    }


@app.post("/api/models/ollama/start")
def ollama_start():
    result = ollama.ensure_running(wait=30.0)
    journal.append("model", "Ollama çalışma zamanı başlatma isteği",
                   data=result)
    if not result.get("ok"):
        raise HTTPException(500, result.get("error", "Başlatılamadı"))
    return result


@app.post("/api/models/ollama/sync")
def ollama_sync():
    """Ollama'daki modelleri envantere öneri olarak ekler (etkinleştirme onaylı)."""
    st = ollama.status()
    if not st["reachable"]:
        started = ollama.ensure_running()
        if not started.get("ok"):
            raise HTTPException(500, started.get("error", "Ollama açılamadı"))
    added = ollama.sync_inventory(models)
    journal.append("model", f"Ollama envanter senkronu: {len(added)} yeni kayıt",
                   data={"added": [a["id"] for a in added]})
    return {"added": added, "total_ollama": len(ollama.list_models())}


@app.post("/api/models/add")
def add_model(body: ModelAddIn):
    # docs/06: ekleme her zaman onay kapısından geçer
    action = Action(type=ActionType.MODEL_MANAGE,
                    detail=f"add {body.name}", approved=True)
    decision = engine.evaluate(action)
    if not decision.allowed:
        _journal_decision(action, decision)
        raise HTTPException(403, decision.reason)
    rec = models.add(body.name, body.path, license=body.license,
                     tasks=body.tasks, notes=body.notes,
                     size_bytes=body.size_bytes, backend=body.backend,
                     runtime_ref=body.runtime_ref)
    journal.append("model", f"Model envantere eklendi: {body.name}",
                   data={"model_id": rec.id, "path": body.path,
                         "backend": body.backend})
    return rec.to_dict()


@app.post("/api/models/{mid}/enable")
def enable_model(mid: str, enabled: bool = True):
    action = Action(type=ActionType.MODEL_MANAGE,
                    detail=f"{'enable' if enabled else 'disable'} {mid}",
                    approved=True)
    decision = engine.evaluate(action)
    if not decision.allowed:
        raise HTTPException(403, decision.reason)
    if not models.set_enabled(mid, enabled):
        raise HTTPException(404, "Model bulunamadı")
    journal.append("model", f"Model {'etkinleştirildi' if enabled else 'devre dışı'}: {mid}")
    return {"id": mid, "enabled": enabled}


class ModelActiveIn(BaseModel):
    model_id: str


@app.post("/api/models/active")
def set_active_model(body: ModelActiveIn):
    """Aktif modeli değiştirir (envanter kaydı + active_model.json)."""
    rec = models.get(body.model_id)
    if not rec:
        raise HTTPException(404, "Model bulunamadı")
    action = Action(type=ActionType.MODEL_MANAGE,
                    detail=f"activate {rec.id}", approved=True)
    decision = engine.evaluate(action)
    if not decision.allowed:
        raise HTTPException(403, decision.reason)
    if not rec.enabled:
        models.set_enabled(rec.id, True)
    _set_active_id(rec.id)
    journal.append("model", f"Aktif model değiştirildi: {rec.name}",
                   data={"model_id": rec.id})
    return {"ok": True, "active": rec.name}


@app.post("/api/models/{mid}/profile")
def set_model_profile(mid: str, profile: str = "dengeli"):
    """Modelin performans profilini ayarla (hizli|dengeli|derin|izole)."""
    if profile not in ("hizli", "dengeli", "derin", "izole"):
        raise HTTPException(400, "Geçersiz profil")
    rec = models.get(mid)
    if not rec:
        raise HTTPException(404, "Model bulunamadı")
    # Profil alanını güncelle (envanter JSON'unda)
    records = models._load()
    for r in records:
        if r.get("id") == mid:
            r["profile"] = profile
    models._save(records)
    journal.append("model", f"Profil ayarlandı: {mid} → {profile}")
    return {"id": mid, "profile": profile}


@app.post("/api/models/{mid}/unload")
def unload_model(mid: str):
    """Modeli bellekten boşalt (llama-server kapat / ollama keep_alive=0)."""
    rec = models.get(mid)
    if not rec:
        raise HTTPException(404, "Model bulunamadı")
    if rec.backend == "gguf":
        result = llm.stop()
        journal.append("model", f"Model boşaltıldı: {mid}", data=result)
        return result
    if rec.backend != "ollama":
        raise HTTPException(400, "Desteklenmeyen backend")
    result = ollama.unload(_ollama_model_name(rec))
    journal.append("model", f"Model boşaltıldı: {mid}", data=result)
    return result


@app.post("/api/models/start")
def start_model(body: ModelStartIn):
    rec = models.get(body.model_id)
    if not rec:
        raise HTTPException(404, "Model bulunamadı")
    if not rec.enabled:
        raise HTTPException(400, "Model önce etkinleştirilmeli")
    if rec.backend == "ollama":
        st = ollama.ensure_running(wait=30.0)
        if not st.get("ok"):
            raise HTTPException(500, st.get("error", "Ollama açılamadı"))
        name = _ollama_model_name(rec)
        w = ollama.warmup(name)
        journal.append("model", f"Ollama modeli belleğe alınıyor: {name}",
                       data={"has_error": "error" in w})
        return {"ok": "error" not in w, "backend": "ollama", "model": name,
                "warmup": w if "error" in w else "yüklendi"}
    # gguf → llama.cpp: dosyayı doğrula, belleğe sığdığını kontrol et,
    # sunucuyu modeliyle başlat
    if not Path(rec.path).exists():
        raise HTTPException(400, f"Model dosyası bulunamadı: {rec.path}")
    fit_warn = _model_fit_warning(rec)
    if fit_warn:
        raise HTTPException(400, fit_warn)
    _la = _load_args(rec.path)
    _ngl = (body.n_gpu_layers if body.n_gpu_layers is not None
            else _la["n_gpu_layers"])
    _ctx = body.ctx_size or _la["ctx_size"]
    result = llm.ensure_model(rec.path, n_gpu_layers=_ngl,
                              ctx_size=_ctx,
                              extra_args=_la["extra_args"])
    ctx_warn = _ctx_fit_warning(rec, _ctx)
    journal.append("model", f"Model başlatma: {rec.name}",
                   data={"ok": result.get("ok"), "error": result.get("error")})
    if not result.get("ok"):
        raise HTTPException(500, result.get("error", "Başlatılamadı"))
    out = {"ok": True, "backend": "llama.cpp", "model": rec.name,
           "loaded_model": rec.path, "status": result.get("status")}
    if ctx_warn:
        out["warning"] = ctx_warn
    return out


@app.post("/api/models/stop")
def stop_model():
    return llm.stop()


class BenchIn(BaseModel):
    model_ids: list[str]
    max_tokens: int = 96


_BENCH_PROMPT = [
    {"role": "user", "content":
     "Sadece şu sayıları virgülle yaz, başka hiçbir şey ekleme: "
     "birden yirmiye kadar Türkçe sayıların İngilizcesi."}]


@app.post("/api/bench")
def bench_models(body: BenchIn):
    """Karşılaştırmalı model testi: her modeli sırayla belleğe alır,
    sabit prompt gönderir, süre + token hızını ölçer. Bitince daha
    önce yüklü modeli geri yükler."""
    if not 1 <= len(body.model_ids) <= 4:
        raise HTTPException(400, "1-4 model seçin")
    import time as _t
    _lm = getattr(llm, "loaded_model", None)
    prev_path = _lm() if callable(_lm) else None
    prev_active = _active_model(prefer_chat=True)
    results = []
    for mid in body.model_ids:
        rec = models.get(mid)
        if not rec or rec.backend != "gguf":
            results.append({"id": mid, "ok": False,
                            "error": "gguf model değil veya yok"})
            continue
        if not Path(rec.path).exists():
            results.append({"id": mid, "ok": False,
                            "error": "dosya yok"})
            continue
        warn = _model_fit_warning(rec)
        if warn:
            results.append({"id": mid, "ok": False, "error": warn})
            continue
        t0 = _t.time()
        load = llm.ensure_model(rec.path)
        if not load.get("ok"):
            results.append({"id": mid, "ok": False,
                            "error": load.get("error", "yüklenemedi")})
            continue
        load_s = _t.time() - t0
        t1 = _t.time()
        r = llm.chat(_BENCH_PROMPT, max_tokens=body.max_tokens,
                     temperature=0.0)
        gen_s = _t.time() - t1
        usage = r.get("usage") or {}
        ct = usage.get("completion_tokens") or 0
        results.append({
            "id": mid, "name": rec.name, "ok": bool(r.get("ok")),
            "load_s": round(load_s, 1), "gen_s": round(gen_s, 2),
            "completion_tokens": ct,
            "tok_s": round(ct / gen_s, 1) if gen_s > 0 and ct else None,
            "reply": (r.get("reply") or "")[:120],
            "error": r.get("error")})
        journal.append("model", f"Benchmark: {rec.name}",
                       data={"tok_s": results[-1].get("tok_s"),
                             "load_s": round(load_s, 1)})
    # önceki modeli geri yükle
    if prev_path:
        try:
            llm.ensure_model(prev_path)
        except Exception:
            pass
    if prev_active:
        _set_active_id(prev_active.id)
    return {"results": results}


@app.get("/api/telemetry")
def telemetry():
    """Canlı telemetri: RAM, GPU (VRAM/sıcaklık/kullanım), token hızları."""
    from jarviscore.core.telemetry import snapshot
    st = llm.status()
    return snapshot(llm.base_url if st.get("reachable") else None, st)


@app.get("/api/models/manager")
def models_manager():
    """Model Yöneticisi — her model için VRAM/RAM yerleşim planı.

    'tam_gpu' her şey GPU'da, 'cpu_moe' MoE uzmanları CPU'da,
    'kismi_gpu' hesaplanan katman sayısı GPU'da, 'cpu' tamamen RAM.
    """
    from jarviscore.core.model_manager import manager_report
    active = _active_model(prefer_chat=True)
    return manager_report(
        models.all(),
        ctx_size=int(settings.get("models", "ctx_size", 8192)),
        active_id=active.id if active else None,
        loaded_path=llm.loaded_model())


@app.get("/api/routing")
def get_routing():
    """Rol-bazlı model yönlendirme tablosu (kategori -> model id)."""
    from jarviscore.core.routing import routing, CATEGORIES
    return {"routes": routing.get(), "categories": list(CATEGORIES)}


class RoutingIn(BaseModel):
    category: str
    model_id: str = ""


@app.post("/api/routing")
def set_routing(body: RoutingIn):
    from jarviscore.core.routing import routing
    if not routing.set(body.category, body.model_id):
        raise HTTPException(400, f"Geçersiz kategori: {body.category}")
    journal.append("model", f"Yönlendirme: {body.category} -> "
                   f"{body.model_id or '(otomatik)'}")
    return {"ok": True, "routes": routing.get()}


# ---------- MCP (Model Context Protocol) ----------

@app.get("/api/mcp")
def mcp_status():
    """Kayıtlı MCP sunucuları + keşfedilen araçlar."""
    return {"servers": _mcp.status(), "tools": _mcp.all_tools()}


class MCPServerIn(BaseModel):
    name: str
    command: str
    args: list[str] = []
    env: dict[str, str] = {}


@app.post("/api/mcp/servers")
def mcp_add_server(body: MCPServerIn):
    rec = _mcp.add_server(name=body.name, command=body.command,
                          args=body.args, env=body.env)
    journal.append("system", f"MCP sunucusu eklendi: {rec['name']}")
    return {"ok": True, "server": rec}


@app.delete("/api/mcp/servers/{sid}")
def mcp_remove_server(sid: str):
    if not _mcp.remove_server(sid):
        raise HTTPException(404, "Sunucu bulunamadı")
    return {"ok": True}


class MCPEnableIn(BaseModel):
    enabled: bool


@app.post("/api/mcp/servers/{sid}/enable")
def mcp_enable_server(sid: str, body: MCPEnableIn):
    if not _mcp.set_enabled(sid, body.enabled):
        raise HTTPException(404, "Sunucu bulunamadı")
    _register_mcp_tools(refresh=True)
    return {"ok": True}


@app.post("/api/mcp/refresh")
def mcp_refresh():
    """Tüm sunucuların araç listelerini yeniden keşfeder."""
    n = _register_mcp_tools(refresh=True)
    return {"ok": True, "registered": n, "tools": _mcp.all_tools()}


class MCPCallIn(BaseModel):
    server: str
    tool: str
    arguments: dict = {}


@app.post("/api/mcp/call")
def mcp_call(body: MCPCallIn):
    """Doğrudan MCP araç çağrısı (test amaçlı — politika uygulanır)."""
    action = Action(type=ActionType.RUN_COMMAND,
                    command=f"mcp:{body.server}:{body.tool}")
    d = engine.evaluate(action)
    if not d.allowed:
        raise HTTPException(403, d.reason)
    res = _mcp.call(body.server, body.tool, body.arguments)
    journal.append("tool", f"MCP test çağrısı: {body.server}:{body.tool}",
                   data={"ok": res.get("ok")})
    return {"ok": res.get("ok"), "text": _mcp_text(res), "raw": res}


# ---------- skill adayları (skill-from-success) ----------

from jarviscore.core import skills as _skills


@app.get("/api/skills")
def skills_list(status: str | None = None):
    return {"skills": _skills.list_skills(status)}


class SkillStatusIn(BaseModel):
    status: str  # approved | rejected | watching


@app.post("/api/skills/{sid}/status")
def skills_set_status(sid: str, body: SkillStatusIn):
    rec = _skills.set_status(sid, body.status)
    if rec is None:
        raise HTTPException(404, "Skill bulunamadı veya geçersiz durum")
    journal.append("system", f"Skill {body.status}: {sid}",
                   data={"skill_id": sid})
    return {"ok": True, "skill": rec}


@app.post("/api/skills/{sid}/invoke")
def skills_invoke(sid: str):
    """Onaylı skill'in tekrar çalıştırma paketini döner."""
    inv = _skills.invoke(sid)
    if inv is None:
        raise HTTPException(404, "Skill yok veya onaylı değil")
    journal.append("tool", f"Skill çağrıldı: {sid}", data={"skill_id": sid})
    return {"ok": True, **inv}


@app.post("/api/skills/{sid}/export")
def skills_export(sid: str):
    """Onaylı skill adayını SKILL.md bilgi paketine dönüştürür."""
    rec = _skills.get(sid)
    if rec is None or rec.get("status") != "approved":
        raise HTTPException(404, "Skill yok veya onaylı değil")
    try:
        res = skillpacks.pack_from_skill(rec)
    except ValueError as e:
        raise HTTPException(400, str(e))
    journal.append("system", f"Skill paketlendi: {res['name']}",
                   data={"skill_id": sid, "pack": res["name"]})
    return res


# ---------- skillpacks (SKILL.md bilgi paketleri — Faz 20) ----------

@app.get("/api/skillpacks")
def skillpacks_list():
    packs = skillpacks.list_packs()
    return {"packs": [{"name": p["name"], "description": p["description"],
                       "triggers": p["triggers"]} for p in packs],
            "dir": str(skillpacks.PACKS_DIR)}


class SkillPackInstallIn(BaseModel):
    path: str
    name: str | None = None


@app.post("/api/skillpacks/install")
def skillpacks_install(body: SkillPackInstallIn):
    """Yerel SKILL.md/dizinini paket olarak kurar (yalnızca .md)."""
    try:
        res = skillpacks.install(Path(body.path), name=body.name)
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e))
    journal.append("system", f"Skill paketi kuruldu: {res['name']}",
                   data={"pack": res["name"]})
    return res


@app.delete("/api/skillpacks/{name}")
def skillpacks_remove(name: str):
    if not skillpacks.remove(name):
        raise HTTPException(404, "Paket bulunamadı")
    journal.append("system", f"Skill paketi kaldırıldı: {name}")
    return {"ok": True}


# ---------- medya (ses / video) ----------

@app.get("/api/media/status")
def media_status():
    st = media.status()
    journal.append("system", "Medya durumu sorgulandı",
                   data={"available": st.get("available")})
    return st


@app.post("/api/media/transcribe")
def media_transcribe(body: TranscribeIn):
    """Ses dosyasını metne çevirir (faster-whisper, media-venv)."""
    p = Path(body.path)
    if not p.exists():
        raise HTTPException(404, f"Ses dosyası bulunamadı: {body.path}")
    result = media.transcribe(
        str(p), language=body.language or _stt_lang(),
        **({"model": body.model} if body.model else {}))
    journal.append("media", f"Transkripsiyon: {p.name}",
                   data={"path": str(p), "ok": result.get("ok"),
                         "language": result.get("language")})
    if not result.get("ok"):
        raise HTTPException(500, result.get("error", "Transkripsiyon başarısız"))
    return result


@app.post("/api/media/upload_image")
async def media_upload_image(file: UploadFile):
    """Görsel yükler; dönen path /api/chat image_path olarak kullanılır."""
    suffix = Path(file.filename or "gorsel.png").suffix.lower()
    if suffix not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        raise HTTPException(400, "Desteklenen biçimler: png/jpg/webp/gif")
    out_dir = Path(r"E:\JarvisCoreModels\uploads")
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"img_{int(time.time()*1000)}{suffix}"
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(400, "Görsel 20 MB sınırını aşıyor")
    dest.write_bytes(data)
    journal.append("media", f"Görsel yüklendi: {file.filename}",
                   data={"path": str(dest), "bytes": len(data)})
    return {"ok": True, "path": str(dest)}


def _ffmpeg_exe() -> str | None:
    """ffmpeg binary'sini çözer — PATH, sonra imageio_ffmpeg paketinin
    kendi binary'si (medya venv'i)."""
    import shutil
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    import glob
    hits = glob.glob(
        r"E:\JarvisCoreModels\runtime\*\Lib\site-packages"
        r"\imageio_ffmpeg\binaries\ffmpeg*.exe")
    return hits[0] if hits else None


def _probe_duration(ff: str, src: Path) -> float | None:
    """ffmpeg -i stderr'inden Duration alanını saniyeye çevirir."""
    import re as _re
    import subprocess as _sp
    try:
        r = _sp.run([ff, "-i", str(src)], capture_output=True, text=True,
                    timeout=30)
        m = _re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)",
                       r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 \
                + float(m.group(3))
    except Exception:
        pass
    return None


class VideoFramesIn(BaseModel):
    path: str
    count: int = 4


def _extract_video_frames(src: Path, count: int = 4) -> list[Path]:
    """Video'dan eşit aralıklı kareler çıkarır (ffmpeg). Boş liste = hata."""
    ff = _ffmpeg_exe()
    if not ff:
        return []
    dur = _probe_duration(ff, src)
    fps = (count / dur) if dur and dur > 0 else 0.5
    fps = max(0.01, min(2.0, fps))
    tag = hashlib.sha1(str(src).encode()).hexdigest()[:10]
    out_dir = DATA / "video_frames" / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("f*.jpg"):
        old.unlink(missing_ok=True)
    import subprocess as _sp
    cmd = [ff, "-y", "-i", str(src), "-vf",
           f"fps={fps:.4f},scale=768:-2", "-frames:v", str(count),
           str(out_dir / "f%02d.jpg")]
    try:
        r = _sp.run(cmd, capture_output=True, timeout=180)
    except _sp.TimeoutExpired:
        return []
    frames = sorted(out_dir.glob("f*.jpg"))
    if not frames:
        return []
    journal.append("media", f"Video kareleri: {src.name} → {len(frames)}",
                   data={"path": str(src), "frames": len(frames)})
    return frames


_VIDEO_EXTS = (".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".wmv")
_VIDEO_INTENT_KEYS = ("analiz", "incele", "izle", "çözümle", "cozümle",
                      "özetle", "ozetle", "ne anlat", "neyi göster",
                      "video", "kare")


def _video_intent_path(message: str) -> Path | None:
    """'X.mp4 analiz et' gibi mesajlardan var olan video yolunu bulur."""
    low = message.lower()
    if not any(k in low for k in _VIDEO_INTENT_KEYS):
        return None
    pats = [r'"([^"]+\.(?:' + "|".join(e[1:] for e in _VIDEO_EXTS) + r'))"',
            r"'([^']+\.(?:" + "|".join(e[1:] for e in _VIDEO_EXTS) + r"))'",
            r"([A-Za-z]:[\\/][^\s\"']+\.(?:"
            + "|".join(e[1:] for e in _VIDEO_EXTS) + r"))"]
    for pat in pats:
        for m in re.finditer(pat, message, re.IGNORECASE):
            p = Path(m.group(1).rstrip(".,;:)"))
            if p.is_file():
                return p
    return None


@app.post("/api/media/video_frames")
def media_video_frames(body: VideoFramesIn):
    """Video dosyasından eşit aralıklı kareler çıkarır — kareler
    /api/chat image_paths olarak vision modeline gönderilebilir."""
    src = Path(body.path)
    action = Action(type=ActionType.READ_LOCAL,
                    path=str(src.expanduser().resolve()), approved=True)
    d = engine.evaluate(action)
    if not d.allowed:
        raise HTTPException(403, d.reason)
    if not src.exists() or not src.is_file():
        raise HTTPException(404, f"Video bulunamadı: {body.path}")
    if src.suffix.lower() not in (".mp4", ".mkv", ".avi", ".mov",
                                  ".webm", ".m4v", ".wmv"):
        raise HTTPException(400, "Desteklenmeyen video biçimi")
    ff = _ffmpeg_exe()
    if not ff:
        raise HTTPException(503, "ffmpeg bulunamadı")
    count = max(1, min(8, int(body.count or 4)))
    frames = _extract_video_frames(src, count)
    if not frames:
        raise HTTPException(500, "Kare üretilemedi")
    dur = _probe_duration(ff, src)
    return {"ok": True, "frames": [str(f) for f in frames],
            "duration_s": dur}


@app.post("/api/media/transcribe_upload")
async def media_transcribe_upload(file: UploadFile, language: str | None = None,
                                  model: str | None = None):
    """Yüklenen ses dosyasını (webm/wav/mp3) metne çevirir."""
    suffix = Path(file.filename or "kayit.webm").suffix or ".webm"
    out_dir = Path(r"E:\JarvisCoreModels\audio\uploads")
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"up_{int(time.time()*1000)}{suffix}"
    dest.write_bytes(await file.read())
    res = media.transcribe(
        str(dest), language=language or _stt_lang() or "tr",
        **({"model": model} if model else {}))
    journal.append("media", f"STT yükleme: {file.filename}",
                   data={"ok": res.get("ok"), "bytes": dest.stat().st_size})
    # Ses kaydı yalnızca metne çevrilmek için kullanılır — metin sohbete
    # kaydedildiği için dosyayı saklamak diski şişirir; hemen sil.
    try:
        dest.unlink(missing_ok=True)
    except OSError:
        pass
    if not res.get("ok"):
        raise HTTPException(500, res.get("error", "Transkripsiyon başarısız"))
    return res


@app.post("/api/media/tts")
def media_tts(body: TtsIn):
    """Metni Türkçe sesle WAV dosyasına sentezler (Piper)."""
    action = Action(type=ActionType.RUN_COMMAND,
                    command=f"tts:{len(body.text)} karakter",
                    detail="Ses sentezi", approved=True)
    decision = engine.evaluate(action)
    if not decision.allowed:
        _journal_decision(action, decision)
        raise HTTPException(403, decision.reason)
    out = body.out_path or str(
        Path(r"E:\JarvisCoreModels\out") / f"tts_{int(time.time())}.wav")
    result = media.synthesize(body.text, out_path=out,
                              voice=body.voice or _tts_voice())
    journal.append("media", f"Ses sentezi: {len(body.text)} karakter",
                   data={"out": out, "ok": result.get("ok")})
    if not result.get("ok"):
        raise HTTPException(500, result.get("error", "Sentez başarısız"))
    return result


@app.post("/api/media/video")
def media_video(body: VideoIn):
    """Metinden video üretimini arka planda başlatır (Wan2.2 TI2V-5B)."""
    action = Action(type=ActionType.RUN_COMMAND,
                    command=f"video:{body.prompt[:80]}",
                    detail="Video üretimi", approved=True)
    decision = engine.evaluate(action)
    if not decision.allowed:
        _journal_decision(action, decision)
        raise HTTPException(403, decision.reason)
    gate = _gpu_busy_reply(force=bool(getattr(body, "force", False)))
    if gate:
        raise HTTPException(409, gate["reply"])
    result = media.generate_video(
        body.prompt, out_path=body.out_path, frames=body.frames,
        steps=body.steps, height=body.height, width=body.width,
        guidance=body.guidance)
    if not result.get("ok"):
        raise HTTPException(409, result.get("error", "Video başlatılamadı"))
    journal.append("media", f"Video üretimi başlatıldı: {body.prompt[:80]}",
                   data={"job_id": result.get("job_id"),
                         "frames": body.frames})
    return result


@app.get("/api/media/video/{job_id}")
def media_video_status(job_id: str):
    job = media.job_status(job_id)
    if not job:
        raise HTTPException(404, "İş bulunamadı")
    return job


@app.get("/api/media/jobs")
def media_jobs():
    return media.video_status()


@app.post("/api/media/jobs/{jid}/cancel")
def media_job_cancel(jid: str):
    return media.cancel_video(jid)


@app.get("/api/media/outputs")
def media_outputs(limit: int = 30):
    """Üretilen medya dosyalarını listeler (galeri/önizleme için)."""
    root = Path(r"E:\JarvisCoreModels\out")
    items = []
    if root.exists():
        files = [f for f in root.rglob("*") if f.is_file()]
        files.sort(key=lambda p: -p.stat().st_mtime)
        for f in files[:limit]:
            st = f.stat()
            items.append({"path": str(f), "name": f.name,
                          "size": st.st_size, "mtime": st.st_mtime,
                          "kind": f.suffix.lstrip(".").lower()})
    return {"items": items}


_MEDIA_SERVE_ROOTS = [Path(r"E:\JarvisCoreModels\out"),
                      Path(r"E:\JarvisCoreModels\audio\out"),
                      Path(r"E:\JarvisCoreModels\video\out"),
                      Path(r"E:\JarvisCoreModels\uploads")]


@app.get("/api/media/file")
def media_file(path: str):
    """Üretilen medya dosyalarını servis eder (yalnızca medya çıktı kökleri)."""
    p = Path(path).resolve()
    if not any(p.is_relative_to(r.resolve()) for r in _MEDIA_SERVE_ROOTS):
        raise HTTPException(403, "Yalnızca medya çıktı dizinleri servis edilir")
    if not p.exists() or not p.is_file():
        raise HTTPException(404, "Dosya bulunamadı")
    return FileResponse(p)


@app.get("/api/preview")
def preview_file(path: str):
    """HTML önizleme — agent'ın yazdığı sayfayı iframe'de gösterir.

    Yalnızca .html/.htm dosyaları; READ_LOCAL politika kapısından geçer.
    """
    p = Path(path).resolve()
    if p.suffix.lower() not in (".html", ".htm"):
        raise HTTPException(400, "Yalnızca .html/.htm önizlenebilir")
    action = Action(type=ActionType.READ_LOCAL, path=str(p))
    d = engine.evaluate(action)
    if not d.allowed:
        _journal_decision(action, d)
        raise HTTPException(403, d.reason)
    if not p.exists() or not p.is_file():
        raise HTTPException(404, "Dosya bulunamadı")
    return FileResponse(p)


# ---------- canlı işlem durumu ----------


@app.get("/api/activity")
def activity():
    """Süren arka plan işlemlerini döner (arayüz canlı durum çubuğu)."""
    now = time.time()
    with _ACTIVITY_LOCK:
        stale = [k for k, v in _ACTIVITIES.items() if now - v["ts"] > 300]
        for k in stale:
            _ACTIVITIES.pop(k, None)
        return {"items": [{"key": k, "text": v["text"]}
                          for k, v in _ACTIVITIES.items()]}


# ---------- dosya gezgini (politika kapılı) ----------


class FsWriteIn(BaseModel):
    path: str
    content: str
    approved: bool = False


@app.get("/api/fs/list")
def fs_list(path: str = "."):
    return tools.list_dir(path).to_dict()


@app.get("/api/fs/read")
def fs_read(path: str):
    return tools.read_file(path).to_dict()


class OpenPathIn(BaseModel):
    path: str


@app.post("/api/fs/open")
def fs_open(body: OpenPathIn):
    """Klasörü/dosyayı Windows Gezgini'nde açar (çıktı klasörü vb.)."""
    p = Path(body.path).expanduser()
    if not p.exists():
        raise HTTPException(404, "Yol bulunamadı")
    subprocess.Popen(["explorer", str(p)])
    journal.append("system", f"Geçiş açıldı: {p}")
    return {"ok": True}


@app.get("/api/fs/file")
def fs_file(path: str):
    """Dosya gezginindeki ikili dosyaları (görsel/PDF) önizleme için servis eder.

    Finansal hedefler reddedilir; okuma politikası INFO risklidir."""
    from jarviscore.policy.finance import finance_hit
    p = Path(path).expanduser().resolve()
    hit, _ = finance_hit(path=str(p))
    if hit:
        raise HTTPException(403, "Finansal hedefe erişim yasak")
    if not p.is_file():
        raise HTTPException(404, "Dosya bulunamadı")
    return FileResponse(p)


@app.post("/api/fs/write")
def fs_write(body: FsWriteIn):
    return tools.write_file(body.path, body.content,
                            approved=body.approved).to_dict()


# ---------- ayarlar ----------


@app.get("/api/settings")
def get_settings():
    return {"values": settings.all(), "schema": settings.schema()}


@app.put("/api/settings/{group}")
def put_settings(group: str, body: dict):
    res = settings.update(group, body)
    applied = res.get("applied", {})
    if not applied and res["errors"]:
        raise HTTPException(400, {"errors": res["errors"]})
    notes = _apply_settings(group, applied) if applied else []
    journal.append("settings", f"Ayar güncellendi: {group}",
                   data={"applied": applied, "errors": res["errors"]})
    return {"ok": True, "applied": applied,
            "errors": res["errors"], "restart_notes": notes}


# ---------- arayüz ----------

WEB = ROOT / "src" / "jarviscore" / "web"
# --- Sohbet oturumları -------------------------------------------------------

class ConversationIn(BaseModel):
    title: str = ""
    project_id: str | None = None


@app.get("/api/conversations")
def conv_list():
    return {"items": conversations.list()}


@app.post("/api/conversations")
def conv_create(body: ConversationIn):
    c = conversations.create(body.title, body.project_id)
    return {"ok": True, "conversation": c}


@app.get("/api/conversations-export")
def conv_export():
    """Tüm sohbetleri JSON olarak dışa aktarır (yedek)."""
    return {"items": conversations.all_raw(),
            "exported_at": time.time()}


class ConvImportIn(BaseModel):
    items: list = []


@app.post("/api/conversations-import")
def conv_import(body: ConvImportIn):
    """Dışa aktarılmış sohbetleri yeni id'lerle içe aktarır."""
    n = conversations.import_items(body.items)
    journal.append("system", f"Sohbet içe aktarımı: {n} konuşma")
    return {"ok": True, "imported": n}


@app.get("/api/conversations/{cid}")
def conv_get(cid: str):
    c = conversations.get(cid)
    if not c:
        raise HTTPException(404, "Sohbet bulunamadı")
    return c


@app.get("/api/conversations/{cid}/messages")
def conv_messages(cid: str, before: float | None = None,
                  limit: int = 50):
    """Sayfalı mesaj geçmişi — `before` ile eskiye doğru sayfalar."""
    c = conversations.get(cid)
    if not c:
        raise HTTPException(404, "Sohbet bulunamadı")
    msgs = [m for m in c.get("messages", [])
            if m.get("role") in ("user", "assistant")]
    if before is not None:
        msgs = [m for m in msgs if m.get("ts", 0) < before]
    has_more = len(msgs) > limit
    return {"items": msgs[-limit:], "has_more": has_more}


@app.patch("/api/conversations/{cid}")
def conv_rename(cid: str, body: ConversationIn):
    if not conversations.rename(cid, body.title):
        raise HTTPException(404, "Sohbet bulunamadı")
    return {"ok": True}


class BranchIn(BaseModel):
    up_to: int = 0   # bu indeks dahil önceki mesajlar yeni sohbete kopyalanır


@app.post("/api/conversations/{cid}/branch")
def conv_branch(cid: str, body: BranchIn):
    """Sohbeti bir noktadan dallandırır: ilk N mesajı yeni sohbete kopyalar."""
    if body.up_to < 1:
        raise HTTPException(400, "up_to >= 1 olmalı")
    nc = conversations.branch(cid, body.up_to - 1)
    if not nc:
        raise HTTPException(404, "Sohbet bulunamadı")
    return {"ok": True, "conversation": nc}


@app.delete("/api/conversations/{cid}")
def conv_delete(cid: str):
    if not conversations.delete(cid):
        raise HTTPException(404, "Sohbet bulunamadı")
    return {"ok": True}


class MsgEditIn(BaseModel):
    content: str


@app.patch("/api/conversations/{cid}/messages/{idx}")
def conv_edit_message(cid: str, idx: int, body: MsgEditIn):
    """Mesaj içeriğini yerinde günceller (kullanıcı mesajı düzeltmesi)."""
    if not conversations.get(cid):
        raise HTTPException(404, "Sohbet bulunamadı")
    if not conversations.update_message(cid, idx, body.content[:20000]):
        raise HTTPException(404, "Mesaj bulunamadı")
    return {"ok": True}


# --- Sürüm / canlı güncelleme -----------------------------------------------

_BUILD_CACHE = {"ui": "", "code": "", "ts": 0.0}


def _hash_paths(paths) -> str:
    import hashlib
    h = hashlib.sha1()
    for f in sorted(paths):
        try:
            st = f.stat()
            h.update(f"{f.name}:{st.st_mtime_ns}".encode())
        except OSError:
            pass
    return h.hexdigest()[:12]


def _build_id() -> dict[str, str]:
    """Kaynak parmak izleri — ui (arayüz) ve code (backend) ayrı.

    Arayüz değişince sayfa yenilemek yeter; kod değişince uygulama
    yeniden başlatılmalı. UI bunu ayırt edebilsin diye iki hash döner.
    """
    now = time.time()
    if now - _BUILD_CACHE["ts"] < 10:
        return {"ui": _BUILD_CACHE["ui"], "code": _BUILD_CACHE["code"]}
    src = list((ROOT / "src").rglob("*.py"))
    _BUILD_CACHE["ui"] = _hash_paths([WEB / "index.html"])
    _BUILD_CACHE["code"] = _hash_paths(src)
    _BUILD_CACHE["ts"] = now
    return {"ui": _BUILD_CACHE["ui"], "code": _BUILD_CACHE["code"]}


@app.get("/api/version")
def version():
    b = _build_id()
    return {"build": b["code"], "ui": b["ui"], "version": "0.1"}


@app.post("/api/system/restart")
def system_restart():
    """Uygulamayı güncellemek için yeniden başlatır.

    desktop.py içinde uvicorn bir thread olduğundan tüm süreci yeniden
    başlatmak gerekir; yardımcı betik birkaç saniye sonra yeni süreci
    başlatıp eskisini kapatır. Kullanıcı onayı UI'da alınır.
    """
    journal.append("system", "Uygulama yeniden başlatma istendi",
                   data={"build": _build_id()["code"]})
    helper = ROOT / "tools" / "restart_app.py"
    # cmd /c start ile başlat: helper'ın ebeveyni cmd olur ve cmd hemen
    # çıkar → helper sunucu ağacından kopar; aksi halde taskkill /T
    # helper'ı da öldürüp restart hiç gerçekleşmez.
    subprocess.Popen(
        ["cmd", "/c", "start", "", "/min",
         sys.executable, str(helper), str(os.getpid())],
        cwd=str(ROOT), creationflags=getattr(
            subprocess, "CREATE_NO_WINDOW", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True, "restarting": True,
            "note": "Uygulama birkaç saniye içinde yeniden başlayacak."}


app.mount("/static", StaticFiles(directory=WEB), name="static")

_apply_all_settings()


@app.get("/")
def index():
    # no-cache: tarayıcı/WebView2 eski index.html'i cache'leyip
    # güncellemeleri göstermiyordu — her açılışta ETag ile yeniden doğrula
    return FileResponse(WEB / "index.html",
                        headers={"Cache-Control": "no-cache"})


@app.get("/m")
def mobile():
    """Hafif mobil arayüz — telefondan minimal sohbet."""
    return FileResponse(WEB / "mobile.html",
                        headers={"Cache-Control": "no-cache"})
