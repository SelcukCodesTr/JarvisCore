"""FastAPI istek/yanıt şemaları (Faz C3).

app.py içinden ayrıldı; geriye dönük uyumluluk için oradan yeniden dışa aktarılır.
"""

from __future__ import annotations

from pydantic import BaseModel


class ChatIn(BaseModel):
    message: str
    project_id: str | None = None
    mode: str | None = None
    model: str | None = None          # envanter model id veya ollama adı
    image_path: str | None = None     # görsel anlama için resim dosyası
    image_paths: list[str] | None = None  # çoklu görsel (en fazla 4)
    conversation_id: str | None = None  # sohbet oturumu
    no_plan: bool = False             # plan modu içinde çağrıldı (özyineleme koruması)
    resume_run_id: str | None = None  # agentruns kaydı — kesinti sonrası otomatik devam
    run_kind: str | None = None       # agentruns.kind — chat/routine/team
    artifact_id: str | None = None    # Eserler panelinde açık eser (canvas bağlamı)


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
    profile: str = ""          # boş = varsayılan 'dengeli'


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
    source: str | None = None            # knowledge_ingest: yol|url|metin
    title: str | None = None             # knowledge_ingest: belge başlığı
    project_id: str | None = None        # araç çağrısına proje bağlamı
    k: int | None = None                 # knowledge_search: sonuç sayısı
    arguments: dict | None = None     # MCP araç argümanları (JSON nesnesi)
    approved: bool = False
    approval_token: str | None = None  # S30 — /api/tools/approve çıktısı
    timeout: int = 60
    job_id: str | None = None          # job_status sorgusu
    refresh: bool = False              # read/komut önbelleğini atla (Faz 2)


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
    image: str | None = None        # ilk kare (TI2V) — karakter/sahne kilidi
    series: str | None = None       # seri adı/id — karakter kilidi prompt'a eklenir


class ImageIn(BaseModel):
    prompt: str
    out_path: str | None = None
    width: int | None = None
    height: int | None = None
    steps: int | None = None
    seed: int | None = None
    count: int = 1               # seri üretim — 1-8 varyasyon
    series: str | None = None    # seri adı/id — karakter kilidi
    ref: str | None = None       # referans görsel — img2img modu
    denoise: float | None = None # img2img gücü (varsayılan 0.72)

