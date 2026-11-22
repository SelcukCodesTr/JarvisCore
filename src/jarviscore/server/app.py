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
    ReminderStore, norm_special, special_days, special_label,
    special_names)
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
        n = len(_chat_routes._pending_tools)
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


# ---------- hatırlatmalar + bildirimler routes/reminders.py'de ----------
from jarviscore.server.routes import reminders as _rem_routes  # noqa: E402
app.include_router(_rem_routes.router)


# ---------- sistem endpoint'leri routes/system.py'de ----------
from jarviscore.server.routes import system as _sys_routes  # noqa: E402
app.include_router(_sys_routes.router)

# ---------- bot/admin endpoint'leri routes/{bots,admin}'de ----------
from jarviscore.server.routes import bots as _bots_routes  # noqa: E402
from jarviscore.server.routes import admin as _admin_routes  # noqa: E402
app.include_router(_bots_routes.router)
app.include_router(_admin_routes.router)

# ---------- proje/arsiv/karantina routes/{projects,archive,quarantine}'da ----------
from jarviscore.server.routes import projects as _proj_routes  # noqa: E402
from jarviscore.server.routes import archive as _arch_routes  # noqa: E402
from jarviscore.server.routes import quarantine as _quar_routes  # noqa: E402
app.include_router(_proj_routes.router)
app.include_router(_arch_routes.router)
app.include_router(_quar_routes.router)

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


# ---------- bildirimler routes/reminders.py'de ----------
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
            res = _chat_routes._chat_impl(ChatIn(message=f"[Zamanlanmış görev] {prompt}"))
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

# ---------- sohbet routes/chat'de ----------
from jarviscore.server.routes import chat as _chat_routes  # noqa: E402
app.include_router(_chat_routes.router)

# routes/* _srv uzerinden eristigi chat isimleri — app modulunde __getattr__
# ile routes/chat'e delege edilir (ornegin _pending_tools rebound guvenli).
def __getattr__(name):  # noqa: F811 — PEP 562 modul __getattr__
    try:
        return getattr(_chat_routes, name)
    except AttributeError:
        raise AttributeError(
            f"module 'jarviscore.server.app' has no attribute {name!r}")

