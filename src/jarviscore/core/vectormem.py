"""Vektör hafıza — Qdrant (gömülü local mod) + hashing vektörleştirici.

Harici embedding modeli gerektirmez: token'lar hashing trick ile
sabit boyutlu (384) normalize vektöre çevrilir. Anlamsal değil ama
"şu konudan bahsetmiştik" tarzı yüzeysel benzerlik için yeterli;
gerçek embedding'e geçişte yalnızca ``_vectorize`` değişir.

qdrant-client paketi import anında ``grpc``'yi zorunlu kılıyor; bu
makinede cygrpc DLL'i uygulama denetimiyle engelli olduğundan grpc
kullanılmayan local/REST yolları için modül seviyesinde minimal bir
stub enjekte edilir (aşağıda ``_install_grpc_stub``).

Koleksiyon: ``jc_vectors`` — payload {kind, text, ts, project_id, ref}.
"""

from __future__ import annotations

import hashlib
import math
import re
import sys
import types
import uuid
from pathlib import Path
from typing import Any

_TOKEN_RE = re.compile(r"[\wçğıöşüâ]+", re.UNICODE)
_FOLD = str.maketrans({
    "ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u",
    "â": "a", "î": "i", "û": "u",
})

_FALLBACK_DIM = 384
_dim: int | None = None          # algılanan embedding boyutu
_collection: str | None = None
_client = None
_load_err: str | None = None
_tried = False


def _install_grpc_stub() -> None:
    """cygrpc DLL'i engellenen ortamlarda qdrant-client import'unu kurtarır.

    Yalnızca local/path modu (gömülü depolama) ve REST kullanılır;
    grpc bağlantı kodu hiç çağrılmaz. Stub yalnızca import zincirinin
    ihtiyaç duyduğu attribute'ları karşılar.
    """
    if "grpc" in sys.modules:
        return

    def _mk():
        class _S:
            def __getattr__(self, _n):
                return _mk()

            def __call__(self, *a, **k):
                return _mk()

            def __getitem__(self, _i):
                return _mk()
        return _S

    g = types.ModuleType("grpc")
    g.__getattr__ = lambda n: _mk()  # noqa: E731
    aio = types.ModuleType("grpc.aio")
    aio.__getattr__ = lambda n: _mk()  # noqa: E731
    g.aio = aio
    sys.modules["grpc"] = g
    sys.modules["grpc.aio"] = aio


def _data_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "qdrant"


def _load():
    """QdrantClient'ı bir kez oluşturur (local mod)."""
    global _client, _load_err, _tried
    if _tried:
        return _client is not None
    _tried = True
    try:
        _install_grpc_stub()
        from qdrant_client import QdrantClient  # noqa: PLC0415
        d = _data_dir()
        d.mkdir(parents=True, exist_ok=True)
        _client = QdrantClient(path=str(d))
        return True
    except Exception as e:  # noqa: BLE001 — opsiyonel bağımlılık
        _load_err = str(e)[:200]
        return False


def available() -> bool:
    return _load()


def load_error() -> str | None:
    _load()
    return _load_err


def _hash_vector(text: str) -> list[float]:
    """Hashing trick ile normalize bag-of-words vektörü (yedek yol)."""
    vec = [0.0] * _FALLBACK_DIM
    for tok in _TOKEN_RE.findall(text.lower().translate(_FOLD)):
        h = int.from_bytes(
            hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest(),
            "little")
        vec[h % _FALLBACK_DIM] += 1.0 + min(len(tok), 10) / 10.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _embedder_up() -> bool:
    """bge-m3 embed sunucusu ayakta mı (ucuz port kontrolü)."""
    try:
        from jarviscore.core import embeddings  # noqa: PLC0415
        return bool(embeddings.embedder.available())
    except Exception:  # noqa: BLE001
        return False


def _detect_dim() -> int:
    """Vektör boyutunu bir kez algılar: embedder varsa gerçek boyut,
    yoksa hashing yedeği."""
    global _dim
    if _dim is not None:
        return _dim
    if _embedder_up():
        try:
            from jarviscore.core import embeddings  # noqa: PLC0415
            vecs = embeddings.embedder.embed(["boyut"])
            if vecs and vecs[0]:
                _dim = len(vecs[0])
        except Exception:  # noqa: BLE001
            pass
    if _dim is None:
        _dim = _FALLBACK_DIM
    return _dim


def _embed(text: str) -> list[float]:
    """Metni vektöre çevirir — bge-m3 embedder varsa gerçek embedding,
    yoksa hashing yedeği."""
    dim = _detect_dim()
    if dim != _FALLBACK_DIM:
        try:
            from jarviscore.core import embeddings  # noqa: PLC0415
            vecs = embeddings.embedder.embed([text[:4000]])
            if vecs and vecs[0] and len(vecs[0]) == dim:
                v = vecs[0]
                n = math.sqrt(sum(x * x for x in v)) or 1.0
                return [x / n for x in v]
        except Exception:  # noqa: BLE001
            pass
        # embed başarısız oldu — hashing yedeğine boyut uymuyorsa
        # yine de hash vektörü döndür (koleksiyon dim'i sabit)
        return _hash_vector(text)
    return _hash_vector(text)


def _collection_name() -> str:
    global _collection
    if _collection is None:
        _collection = f"jc_vectors_d{_detect_dim()}"
    return _collection


def _ensure_collection() -> bool:
    if not _load():
        return False
    try:
        from qdrant_client.models import (  # noqa: PLC0415
            Distance, VectorParams)
        name = _collection_name()
        names = {c.name for c in _client.get_collections().collections}
        if name not in names:
            _client.create_collection(
                name,
                vectors_config=VectorParams(size=_detect_dim(),
                                            distance=Distance.COSINE))
        return True
    except Exception as e:  # noqa: BLE001
        globals()["_load_err"] = str(e)[:200]
        return False


def index(kind: str, text: str, *, project_id: str = "",
          ref: str = "", extra: dict | None = None) -> str | None:
    """Metni vektör indeksine ekler; kayıt id'sini döner (yoksa None)."""
    if not text or not _ensure_collection():
        return None
    try:
        from qdrant_client.models import PointStruct  # noqa: PLC0415
        # ref verilmişse deterministik id — aynı kaydı tekrar
        # indekslemek aynı point'i günceller (kopya birikmez)
        rid = (str(uuid.uuid5(uuid.NAMESPACE_URL, f"jc:{kind}:{ref}"))
               if ref else str(uuid.uuid4()))
        payload = {"kind": kind, "text": text[:2000], "ref": ref,
                   "project_id": project_id}
        if extra:
            payload.update({k: str(v)[:200] for k, v in extra.items()})
        _client.upsert(_collection_name(), [PointStruct(
            id=rid, vector=_embed(text), payload=payload)])
        return rid
    except Exception:  # noqa: BLE001 — indeksleme asla ana akışı bozmaz
        return None


def search(query: str, *, k: int = 5, kind: str | None = None,
           project_id: str | None = None) -> list[dict]:
    """Benzer kayıtları döner: [{id, score, kind, text, ...}]."""
    if not query or not _ensure_collection():
        return []
    try:
        from qdrant_client.models import (  # noqa: PLC0415
            FieldCondition, Filter, MatchValue)
        must = []
        if kind:
            must.append(FieldCondition(
                key="kind", match=MatchValue(value=kind)))
        if project_id:
            must.append(FieldCondition(
                key="project_id", match=MatchValue(value=project_id)))
        flt = Filter(must=must) if must else None
        hits = _client.search(
            _collection_name(), query_vector=_embed(query),
            query_filter=flt, limit=max(1, min(k, 50)),
            with_payload=True)
        out = []
        for h in hits:
            p = h.payload or {}
            out.append({
                "id": str(h.id), "score": round(h.score, 4),
                "kind": p.get("kind", ""), "text": p.get("text", ""),
                "ref": p.get("ref", ""),
                "project_id": p.get("project_id", ""),
            })
        return out
    except Exception:  # noqa: BLE001
        return []


def forget_memory(entry_id: str) -> bool:
    """MemoryStore id'sine karşılık gelen indeks kaydını siler."""
    if not _ensure_collection():
        return False
    try:
        from qdrant_client.models import Filter, FieldCondition, MatchValue  # noqa: PLC0415
        _client.delete(
            _collection_name(),
            points_selector=Filter(must=[FieldCondition(
                key="ref", match=MatchValue(value=entry_id))]))
        return True
    except Exception:  # noqa: BLE001
        return False


_backfill_done = False


def sync_memories(store, *, limit: int = 1000) -> int:
    """MemoryStore'daki tüm kayıtları indekse taşır (idempotent).

    Deterministik point id sayesinde tekrar çalıştırmak güvenli;
    yalnızca ilk çağrıda tüm kayıtlar taranır."""
    global _backfill_done
    if _backfill_done:
        return 0
    _backfill_done = True
    n = 0
    try:
        for e in store.recall(limit=limit):
            if index(e.get("kind", "note"), e.get("content", ""),
                     project_id=e.get("project_id") or "",
                     ref=e.get("id", "")):
                n += 1
    except Exception:  # noqa: BLE001
        pass
    return n


def count() -> int:
    if not _ensure_collection():
        return 0
    try:
        return int(_client.count(_collection_name(), exact=True).count)
    except Exception:  # noqa: BLE001
        return 0


def status() -> dict:
    ok = _load()
    return {
        "qdrant": ok,
        "path": str(_data_dir()),
        "collection": _collection_name() if ok else "jc_vectors",
        "points": count() if ok else 0,
        "error": _load_err if not ok else None,
    }
