"""Bilgi besleme hattı (RAG ingestion) — dosya/URL/metin → parça → vektör indeks.

Kullanıcı "şu PDF'yi okut", "şu sayfayı kaydet", "bunu bilgi olarak
ekle" dediğinde içerik parçalara bölünüp ``vectormem``'e ``kind="doc"``
olarak girer; sonraki sohbet turlarında anlamsal aramayla bağlama
düşer (mevcut ``_vm.search`` kind filtresiz çalıştığı için doc
parçaları anılarla aynı havuzdan gelir).

Kayıt defteri ``data/docs.json`` — her ingestion deterministik
``doc_id`` üretir (dosya yolu / URL hash'i); aynı kaynağın tekrar
indekslenmesi eski parçaları silip yenileriyle değiştirir.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
DOCS_FILE = DATA / "docs.json"

MAX_FILE_BYTES = 25 * 1024 * 1024      # 25 MB
MAX_TEXT_CHARS = 400_000               # belge başına ~100k token
MAX_CHUNKS = 400
CHUNK_SIZE = 1400
MAX_DIR_FILES = 50

# Metin olarak doğrudan okunabilen uzantılar
_TEXT_EXT = {
    ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".json",
    ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".c", ".h", ".cpp",
    ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".kt",
    ".sql", ".sh", ".bash", ".ps1", ".bat", ".css", ".scss", ".xml",
    ".html", ".htm", ".svg",
}
# Yapısal belge — özel çıkarıcı gerekir
_DOC_EXT = {".pdf", ".docx"}

_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# metin çıkarımı
# ---------------------------------------------------------------------------

def _pdf_text(path: Path) -> str:
    try:
        from pypdf import PdfReader  # noqa: PLC0415
    except ImportError as e:
        raise ValueError(
            "PDF okumak için 'pypdf' gerekli — "
            "`py -3.12 -m pip install pypdf`") from e
    reader = PdfReader(str(path))
    parts: list[str] = []
    for i, page in enumerate(reader.pages):
        if i >= 300:  # sayfa sınırı — devasa PDF'ler tokenize edilemez
            break
        try:
            parts.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 — bozuk sayfa atlanır
            continue
    return "\n\n".join(parts)


def _docx_text(path: Path) -> str:
    """DOCX = zip(word/document.xml) — stdlib ile metin çıkarımı."""
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml")
    root = ET.fromstring(xml)
    paras: list[str] = []
    for p in root.iter(ns + "p"):
        line = "".join(t.text or "" for t in p.iter(ns + "t")).strip()
        if line:
            paras.append(line)
    return "\n".join(paras)


def extract_text(path: Path) -> str:
    """Dosya uzantısına göre metin çıkarır; desteklenmeyen → ValueError."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _pdf_text(path)
    if ext == ".docx":
        return _docx_text(path)
    if ext in _TEXT_EXT:
        raw = path.read_bytes()
        text = raw.decode("utf-8", "replace")
        if ext in (".html", ".htm", ".svg"):
            text = re.sub(r"(?s)<script[^>]*>.*?</script>", " ", text)
            text = re.sub(r"(?s)<style[^>]*>.*?</style>", " ", text)
            text = re.sub(r"(?s)<[^>]+>", " ", text)
            text = re.sub(r"[ \t]+", " ", text)
        return text
    raise ValueError(f"desteklenmeyen dosya türü: {ext or '(uzantısız)'}")


# ---------------------------------------------------------------------------
# parçalama
# ---------------------------------------------------------------------------

def _hard_split(text: str, size: int = CHUNK_SIZE) -> list[str]:
    """Uzun paragraf için kelime sınırında sert bölme."""
    out: list[str] = []
    while len(text) > size:
        cut = text.rfind(" ", 0, size)
        if cut < size // 2:
            cut = size
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        out.append(text)
    return out


def chunk_text(text: str, size: int = CHUNK_SIZE) -> list[str]:
    """Paragraf-duyarlı parçalama; dev parçalar kelime sınırında bölünür."""
    text = re.sub(r"\n{3,}", "\n\n", (text or "").strip())
    if not text:
        return []
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    cur = ""
    for para in (p.strip() for p in text.split("\n\n")):
        if not para:
            continue
        if len(para) > size:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.extend(_hard_split(para, size))
            continue
        cand = f"{cur}\n\n{para}" if cur else para
        if len(cand) <= size:
            cur = cand
        else:
            if cur:
                chunks.append(cur)
            cur = para
    if cur:
        chunks.append(cur)
    return chunks[:MAX_CHUNKS]


# ---------------------------------------------------------------------------
# kayıt defteri (data/docs.json)
# ---------------------------------------------------------------------------

def _load_registry() -> dict[str, Any]:
    try:
        return json.loads(DOCS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"docs": {}}


def _save_registry(data: dict[str, Any]) -> None:
    DOCS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DOCS_FILE.with_name(DOCS_FILE.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, DOCS_FILE)


def list_docs() -> list[dict]:
    docs = _load_registry().get("docs") or {}
    out = [dict(d) for d in docs.values()]
    out.sort(key=lambda d: d.get("ingested_at") or 0, reverse=True)
    return out


# ---------------------------------------------------------------------------
# ingestion
# ---------------------------------------------------------------------------

def _doc_id_for(source: str, title: str = "") -> str:
    """Aynı kaynak tekrar indekslenirse aynı id — upsert semantiği."""
    if source:
        return "d" + hashlib.sha1(
            source.encode("utf-8", "ignore")).hexdigest()[:11]
    return "d" + uuid.uuid4().hex[:11]


def ingest_text(text: str, *, title: str = "", source: str = "",
                project_id: str = "") -> dict[str, Any]:
    """Serbest metni parçalayıp vektör indeksine yazar."""
    text = (text or "").strip()[:MAX_TEXT_CHARS]
    if not text:
        return {"ok": False, "error": "içerik boş"}
    from . import vectormem  # noqa: PLC0415
    doc_id = _doc_id_for(source, title)
    chunks = chunk_text(text)
    if not chunks:
        return {"ok": False, "error": "parça üretilemedi"}
    # aynı doc_id'nin eski parçalarını temizle (yeniden indeksleme)
    removed = vectormem.delete_payload("doc", doc_id)
    head = f"[{title or source or 'belge'}]"
    n = 0
    for i, ch in enumerate(chunks):
        rid = vectormem.index(
            "doc", f"{head}\n{ch}", project_id=project_id or "",
            ref=f"doc:{doc_id}:{i}",
            extra={"doc": doc_id, "title": (title or "")[:120],
                   "source": (source or "")[:200]})
        if rid:
            n += 1
    meta = {"id": doc_id, "title": (title or source or "İsimsiz")[:120],
            "source": (source or "")[:300], "project_id": project_id or "",
            "kind": "text", "chars": len(text), "chunks": n,
            "ingested_at": time.time()}
    with _LOCK:
        data = _load_registry()
        data.setdefault("docs", {})[doc_id] = meta
        _save_registry(data)
    return {"ok": True, "doc": meta, "indexed": n,
            "replaced": removed}


def ingest_file(path: str | Path, *, project_id: str = "") -> dict[str, Any]:
    """Tek dosyayı okur ve indeksler. Politika kapısı çağıranın işi."""
    p = Path(path).expanduser()
    try:
        p = p.resolve()
    except Exception:  # noqa: BLE001
        pass
    if not p.is_file():
        return {"ok": False, "error": f"dosya bulunamadı: {path}"}
    try:
        if p.stat().st_size > MAX_FILE_BYTES:
            return {"ok": False,
                    "error": f"dosya çok büyük (sınır {MAX_FILE_BYTES // 2**20}MB)"}
        text = extract_text(p)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}
    if not text.strip():
        return {"ok": False, "error": "içerik çıkarılamadı (boş belge?)"}
    return ingest_text(text, title=p.stem, source=str(p),
                       project_id=project_id)


def ingest_dir(path: str | Path, *, project_id: str = "",
               max_files: int = MAX_DIR_FILES) -> dict[str, Any]:
    """Klasördeki desteklenen dosyaları tek seferde indeksler."""
    root = Path(path).expanduser()
    try:
        root = root.resolve()
    except Exception:  # noqa: BLE001
        pass
    if not root.is_dir():
        return {"ok": False, "error": f"klasör bulunamadı: {path}"}
    files: list[Path] = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in (_TEXT_EXT | _DOC_EXT):
            files.append(p)
        if len(files) >= max_files:
            break
    if not files:
        return {"ok": False,
                "error": "desteklenen dosya yok (txt/md/code/pdf/docx)"}
    done, failed = [], []
    for p in files:
        try:
            if p.stat().st_size > MAX_FILE_BYTES:
                failed.append({"path": str(p), "error": "çok büyük"})
                continue
            text = extract_text(p)
            res = ingest_text(text, title=p.stem, source=str(p),
                              project_id=project_id)
            (done if res.get("ok") else failed).append(
                {"path": str(p),
                 **({"doc_id": res["doc"]["id"],
                     "chunks": res["indexed"]}
                    if res.get("ok") else {"error": res.get("error")})})
        except Exception as e:  # noqa: BLE001
            failed.append({"path": str(p), "error": str(e)[:120]})
    return {"ok": True, "files": len(files), "ingested": len(done),
            "failed": failed[:10], "docs": done[:20]}


def ingest_url(url: str, *, project_id: str = "") -> dict[str, Any]:
    """Web sayfasını çekip indeksler (fetch_url http/https kısıtlı)."""
    from .websearch import websearch  # noqa: PLC0415
    out = websearch.fetch_url(url, max_chars=80_000, timeout=30)
    if out.get("error") or not (out.get("text") or "").strip():
        return {"ok": False,
                "error": out.get("error") or "içerik alınamadı"}
    title = out.get("title") or url
    text = f"{title}\n{out.get('url') or url}\n\n{out['text']}"
    return ingest_text(text, title=title,
                       source=out.get("url") or url,
                       project_id=project_id)


def remove(doc_id: str) -> bool:
    """Belgeyi indeksten ve kayıt defterinden siler."""
    from . import vectormem  # noqa: PLC0415
    with _LOCK:
        data = _load_registry()
        existed = doc_id in (data.get("docs") or {})
        if existed:
            data["docs"].pop(doc_id)
            _save_registry(data)
    vectormem.delete_payload("doc", doc_id)
    return existed
