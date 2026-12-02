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
import threading
import time
import types
import uuid
from pathlib import Path
from typing import Any

_TOKEN_RE = re.compile(r"[\wçğıöşüâ]+", re.UNICODE)
_FOLD = str.maketrans({
    "ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u",
    "â": "a", "î": "i", "û": "u",
})

# Gürültü/anlamsız-anı süzgeci — saha şikayeti: pytest fixture
# projelerinin "Proje kökü: ...\Temp\pytest-..." decision kayıtları ve
# test-id'li ("P"/"p1") girdiler her soruya ~0.52 skorla düşüp
# bağlamı kirletiyordu. Üç sinyal: (1) metinde pytest/geçici-dizin
# yolu, (2) "Proje kökü:" kaydının işaret ettiği yol artık yok
# (silinmiş/geçici proje — gerçek projeler de aynı mantıkla düşer,
# istenen davranış), (3) anlık proje id'si gerçek format değil
# (uuid4.hex[:12] = 12 karakter; test fixture'ları "P"/"p1" gibi).
_NOISE_PATH_RE = re.compile(
    r"pytest-of-|AppData[\\/]+Local[\\/]+Temp[\\/]+pytest|"
    r"[\\/]Temp[\\/]pytest", re.IGNORECASE)
_PROJE_KOKU_RE = re.compile(r"^Proje kökü:\s*(.+?)(?:\s*\(sınıf:.*)?$")


def is_noise_entry(kind: str, text: str, project_id: str = "") -> bool:
    """Anının gürültü/test-fixture kaynaklı olup olmadığını belirler.

    İndeksleme (index) ve alaka süzgeci (relevant_hits) ortak kullanır;
    prune_noise mevcut indeksi aynı kuralla temizler.
    """
    t = (text or "").strip()
    pid = (project_id or "").strip()
    if pid and len(pid) < 6:
        return True                       # test fixture id'leri
    if _NOISE_PATH_RE.search(t):
        return True
    if kind == "decision" and t.startswith("Proje kökü:"):
        m = _PROJE_KOKU_RE.match(t)
        if m:
            root = m.group(1).strip().strip('"')
            # Yalnızca açık yol biçimindekiler kontrol edilir —
            # "demo" gibi etiketsiz kökler dokunulmaz.
            if re.match(r"^([A-Za-z]:[\\/]|/|~[\\/])", root):
                try:
                    import os
                    if not os.path.exists(root):
                        return True       # ölü/geçici proje kökü
                except Exception:  # noqa: BLE001
                    pass
    return False


def prune_noise() -> int:
    """İndeksteki gürültü kayıtları siler; silinen sayıyı döner.

    sync_memories sonrası bir kez koşar (boyut başına süreçte bir kez)
    — eski pytest fixture'larının birikimini temizler."""
    if not _ensure_collection():
        return 0
    try:
        ids: list[Any] = []
        offset = None
        while True:
            pts, offset = _client.scroll(
                _collection_name(), limit=256, offset=offset,
                with_payload=True, with_vectors=False)
            for p in pts:
                pay = p.payload or {}
                if is_noise_entry(str(pay.get("kind") or ""),
                                  str(pay.get("text") or ""),
                                  str(pay.get("project_id") or "")):
                    ids.append(p.id)
            if offset is None:
                break
        if ids:
            _client.delete(_collection_name(), points_selector=ids)
        return len(ids)
    except Exception:  # noqa: BLE001
        return 0

_FALLBACK_DIM = 384
_dim: int | None = None            # yalnızca GERÇEK boyut cache'lenir
_probe_fail_at = 0.0               # son başarısız yoklama (cooldown)
_PROBE_RETRY_SEC = 30.0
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
        from marjio.core import embeddings  # noqa: PLC0415
        return bool(embeddings.embedder.available())
    except Exception:  # noqa: BLE001
        return False


def _embed_port_open() -> bool:
    import socket  # noqa: PLC0415
    try:
        with socket.create_connection(("127.0.0.1", 8086), timeout=1):
            return True
    except OSError:
        return False


def _probe_embed_dim(timeout: int = 6) -> int | None:
    """8086'daki embed sunucusuna minik istek atar; boyutu döner.

    Sunucu model yüklerken /v1/embeddings 503 verir — bu durumda
    None döner (caller retry eder). embedder.embed()'in 60sn'lik
    iç timeout'undan çok daha ucuz bir yoklama.
    """
    import json as _json  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415
    try:
        body = _json.dumps({"input": ["boyut"]}).encode()
        req = urllib.request.Request(
            "http://127.0.0.1:8086/v1/embeddings", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = _json.loads(r.read().decode())
        vec = data["data"][0]["embedding"]
        return len(vec) if vec else None
    except Exception:  # noqa: BLE001 — 503/yükleniyor/kapalı hepsi None
        return None


_detect_thread: threading.Thread | None = None


def _detect_dim_bg() -> None:
    """Arka plan boyut tespiti — embed ısınırken çağıranı bloklamaz.

    Eski senkron sürüm ilk search/index'te 18-60sn bekletebiliyordu;
    artık yoklama daemon thread'de koşar, _dim hazır olana dek
    çağıranlar _FALLBACK_DIM ile devam eder (hashing yedeği zaten
    aynı boyutta çalışır)."""
    global _dim, _probe_fail_at
    try:
        if _embedder_up():
            if _embed_port_open():
                for _ in range(2):
                    d = _probe_embed_dim()
                    if d:
                        _dim = d
                        return
                    time.sleep(6)
            else:
                # Sunucu hiç yok — embedder'ın kendi yaşam döngüsü
                # başlatsın
                try:
                    from marjio.core import embeddings  # noqa: PLC0415
                    vecs = embeddings.embedder.embed(["boyut"])
                    if vecs and vecs[0]:
                        _dim = len(vecs[0])
                        return
                except Exception:  # noqa: BLE001
                    pass
        _probe_fail_at = time.time()
    except Exception:  # noqa: BLE001 — tespit hatası sessiz
        _probe_fail_at = time.time()


def _detect_dim() -> int:
    """Embed boyutunu döner — gerçek boyut arka planda tespit edilir.

    İlk çağrılar (tespit bitmeden) _FALLBACK_DIM döner; boyut
    bulununca cache'lenir ve sonraki çağrılar gerçek boyutu verir.
    Başarısızlıkta 30sn cooldown (_PROBE_RETRY_SEC) tekrar denemeyi
    sınırlar — model yükleme penceresinde her index/search'ün
    beklemesini önler.
    """
    global _detect_thread
    if _dim is not None:
        return _dim
    if time.time() - _probe_fail_at < _PROBE_RETRY_SEC:
        return _FALLBACK_DIM
    if _detect_thread is None or not _detect_thread.is_alive():
        _detect_thread = threading.Thread(target=_detect_dim_bg,
                                          daemon=True,
                                          name="vectormem-dim")
        _detect_thread.start()
    return _FALLBACK_DIM


def _http_embed(text: str) -> list[float] | None:
    """8086 embed sunucusuna doğrudan istek atar (süreç yönetimi yok).

    Sunucu hangi süreçte çalışırsa çalışsın (backend embedder'ı veya
    yetim) aynı endpoint'i kullanır — embedder.embed()'in portu
    öldürüp yeniden başlatma davranışını tetiklemez.
    """
    import json as _json  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415
    try:
        body = _json.dumps({"input": [text[:4000]]}).encode()
        req = urllib.request.Request(
            "http://127.0.0.1:8086/v1/embeddings", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = _json.loads(r.read().decode())
        vec = data["data"][0]["embedding"]
        if not vec:
            return None
        n = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / n for x in vec]
    except Exception:  # noqa: BLE001
        return None


_EMBED_CACHE: dict[str, list[float]] = {}
_EMBED_CACHE_MAX = 512


def _embed(text: str) -> list[float] | None:
    """Metni vektöre çevirir — 8086 embed sunucusu varsa gerçek
    embedding, yoksa hashing yedeği. Boyut uyuşmazlığında None
    dönebilir (çağıran index/search'ü boş bırakır).

    Aynı metin tur içinde ~3 kez embed ediliyordu (_impl_ctx
    memory+decision+cross-project aramaları) — deterministik
    sonuç küçük bir cache ile tekrar HTTP'ye gitmez."""
    key = text[:4000]
    hit = _EMBED_CACHE.get(key)
    if hit is not None:
        return hit
    dim = _detect_dim()
    if dim != _FALLBACK_DIM:
        v = _http_embed(text)
        if v is not None and len(v) == dim:
            if len(_EMBED_CACHE) >= _EMBED_CACHE_MAX:
                _EMBED_CACHE.pop(next(iter(_EMBED_CACHE)))
            _EMBED_CACHE[key] = v
            return v
        return None
    return _hash_vector(text)


def _collection_name() -> str:
    # Boyut sonradan yükselebilir (384→1024) — her çağrıda güncel
    # boyuttan türet; eski koleksiyonlar yerinde kalır.
    return f"jc_vectors_d{_detect_dim()}"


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
    if is_noise_entry(kind, text, project_id):
        return None                     # gürültü kayıt hiç indekslenmez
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
        vec = _embed(text)
        if vec is None:
            return None
        _client.upsert(_collection_name(), [PointStruct(
            id=rid, vector=vec, payload=payload)])
        return rid
    except Exception:  # noqa: BLE001 — indeksleme asla ana akışı bozmaz
        return None


def index_async(kind: str, text: str, **kw: Any) -> None:
    """index()'in arka plan sürümü — embed maliyeti (~yüz ms) çağıran
    akışı bloklamasın diye daemon thread'e devreder."""
    threading.Thread(target=lambda: index(kind, text, **kw),
                     daemon=True, name="vectormem-index").start()


def using_semantic_embeddings() -> bool:
    """Gerçek bge-m3 embedding mi aktif? False = hashing fallback
    (skor dağılımı farklı — alaka eşikleri buna göre seçilir).
    Boyut henüz tespit edilmediyse False döner (muhafazakâr)."""
    return _dim is not None and _dim != _FALLBACK_DIM


# Faz 2 — alaka filtresi eşikleri. bge-m3 cosine'da alakasız
# gürültü ~0.5 bandında ("pytest anısı" her soruya 0.52 ile
# düşüyordu); anlamlı eşik ~0.55. Hashing fallback'te skor
# dağılımı farklı — eski 0.1 korunur.
_MIN_SCORE_SEMANTIC = 0.55
_MIN_SCORE_HASH = 0.1
_ENTITY_TOKEN_RE = re.compile(r"[\w-]+[\\/][\w./\\-]+|[\w-]+\.\w{1,6}\b")

# Domain cezası — anlamsal eşik ~0.55 bandında "isbank finans engeli"
# gibi alakasız anılar yine de geçebiliyordu (saha şikayeti). Sorgu ve
# anı metni arasında içerik-kelimesi örtüşmesi yoksa (kaba leksikal
# kontrol — embedding'in kaçırdığı keskin domain ayrımını yakalar)
# eşik yükseltilir. Yalnızca ceza, asla boost yok.
_DOMAIN_STOP = frozenset({
    "bir", "ve", "ile", "için", "icin", "gibi", "kadar", "daha",
    "çok", "cok", "mi", "mı", "mu", "mü", "ne", "bu", "şu", "su",
    "da", "de", "ki", "ama", "veya", "ya", "hem", "ise", "gibi",
    "olan", "olarak", "the", "and", "for", "with", "that", "this",
    "you", "are", "was", "were", "have", "has", "not", "but"})


def _content_tokens(text: str) -> set[str]:
    """Sorgu/anı metninden içerik kelimeleri (≥4 harf, stopword'süz,
    Türkçe katlamalı)."""
    return {t for t in _TOKEN_RE.findall(
        (text or "").lower().translate(_FOLD))
        if len(t) >= 4 and t not in _DOMAIN_STOP}


def _domain_penalty(query: str, text: str) -> float:
    """Sorgu↔anım içerik örtüşmesi yoksa 1.0, varsa 0.0.

    Örtüşme = sorgunun içerik kelimelerinin en az ~%15'i anı
    metninde geçiyor. Sorgu çok kısaysa (≤2 içerik kelimesi)
    karar verilemez → ceza yok."""
    q = _content_tokens(query)
    if len(q) < 3:
        return 0.0
    m = _content_tokens(text)
    if not m:
        return 0.0
    overlap = len(q & m) / len(q)
    return 1.0 if overlap < 0.15 else 0.0


def min_relevant_score() -> float:
    """Aktif embedding moduna göre alaka eşiği (semantic 0.55 /
    hash 0.1)."""
    return (_MIN_SCORE_SEMANTIC if using_semantic_embeddings()
            else _MIN_SCORE_HASH)


def relevant_hits(hits: list[dict], query: str, *,
                  exclude_refs: set[str] | None = None,
                  min_score: float | None = None,
                  max_hits: int | None = None) -> list[dict]:
    """search() sonuçlarını alaka süzgecinden geçirir.

    - ``score <= eşik`` elenir (semantic 0.55 / hash 0.1)
    - ``exclude_refs``'teki kayıtlar atlanır (memory.recall
      kapsamındakiler zaten bağlamda)
    - metni ilk 60 karakteri aynı olan kopyalar tek slota iner
      ("gizli not" x4 israfı)
    - sorgudaki dosya/yol token'ı anı metninde geçiyorsa eşik %18
      esner — "toplanti.md'deki hata" gibi varlık-soru eşleşmeleri
      0.5 bandında da değerlidir
    """
    if min_score is None:
        min_score = min_relevant_score()
    seen_refs = exclude_refs or set()
    qtoks = set(_ENTITY_TOKEN_RE.findall(query or ""))
    out: list[dict] = []
    dup: set[str] = set()
    for h in hits:
        hs = h.get("score", 0)
        htxt = (h.get("text") or "").lower()
        thr = (min_score * 0.82
               if any(t.lower() in htxt for t in qtoks)
               else min_score)
        # Gürültü kayıtlar (pytest fixture'ı, ölü proje kökü, test
        # id'si) indekslenmeden önce süzülür ama eski birikim için
        # sorgu tarafında da çok daha yüksek eşik istenir.
        if is_noise_entry(str(h.get("kind") or ""),
                          str(h.get("text") or ""),
                          str(h.get("project_id") or "")):
            thr = max(thr, min_score * 1.8)
        # Domain cezası — embedding benzerliği yüksek ama sorguyla
        # içerik-kelimesi örtüşmesi olmayan anılar (örn. "isbank
        # finans engeli" notu web-site sohbetine düşmesin) eşik
        # üstü bandda tutulur; leksikal bağlam varsa ceza yok.
        # İstisna: chat/chat_digest kayıtları kullanıcının KENDİ
        # sözleriyle yazılmıştır — ceza "kendi geçmişini hatıramama"
        # üretirdi; muaf tutulur.
        _kind = str(h.get("kind") or "")
        _pen = (_kind not in ("chat", "chat_digest")
                and _domain_penalty(query, str(h.get("text") or "")))
        if hs <= thr or (_pen and hs <= min_score * 1.45):
            continue
        if h.get("ref") in seen_refs:
            continue
        dk = htxt[:60]
        if dk in dup:
            continue
        dup.add(dk)
        out.append(h)
        if max_hits is not None and len(out) >= max_hits:
            break
    return out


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
        qvec = _embed(query)
        if qvec is None:
            return []
        hits = _client.search(
            _collection_name(), query_vector=qvec,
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


def recent(*, project_id: str | None = None, limit: int = 20
           ) -> list[dict]:
    """Son indekslenen kayıtları listeler (skor yok — salt listeleme).

    Proje kokpiti gibi "bu projeye ait vektor anilari goster"
    kullanımları için; semantic arama değildir.
    """
    if not _ensure_collection():
        return []
    try:
        from qdrant_client.models import (  # noqa: PLC0415
            FieldCondition, Filter, MatchValue)
        must = []
        if project_id:
            must.append(FieldCondition(
                key="project_id", match=MatchValue(value=project_id)))
        pts, _ = _client.scroll(
            _collection_name(),
            scroll_filter=Filter(must=must) if must else None,
            limit=max(1, min(limit, 100)),
            with_payload=True, with_vectors=False)
        return [{"id": str(p.id), "kind": (p.payload or {}).get("kind", ""),
                 "text": (p.payload or {}).get("text", ""),
                 "ref": (p.payload or {}).get("ref", ""),
                 "project_id": (p.payload or {}).get("project_id", "")}
                for p in pts]
    except Exception:  # noqa: BLE001
        return []


def delete_payload(key: str, value: str) -> int:
    """Payload alanı eşleşen tüm point'leri siler; silinen sayıyı döner.

    `ingest` belge parçalarını `doc` alanıyla gruplar — yeniden
    indekslemede eski parçalar bu yolla temizlenir."""
    if not _ensure_collection():
        return 0
    try:
        from qdrant_client.models import (  # noqa: PLC0415
            FieldCondition, Filter, MatchValue)
        flt = Filter(must=[FieldCondition(
            key=key, match=MatchValue(value=value))])
        try:
            cnt = int(_client.count(
                _collection_name(), count_filter=flt).count or 0)
        except Exception:  # noqa: BLE001 — count yoksa yine de sil
            cnt = 0
        _client.delete(_collection_name(), points_selector=flt)
        return cnt
    except Exception:  # noqa: BLE001
        return 0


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


def delete_chat(conv_id: str) -> int:
    """Sohbet silindiğinde ``chat:<cid>:*`` ref'li vektör kayıtlarını
    temizler — sohbetler-arası hatırlamanın yetim anı olarak
    kalmasını önler. Silinen point sayısını döner."""
    if not conv_id or not _ensure_collection():
        return 0
    try:
        from qdrant_client.models import (  # noqa: PLC0415
            FieldCondition, Filter, MatchValue)
        prefix = f"chat:{conv_id}:"
        flt = Filter(must=[FieldCondition(
            key="kind", match=MatchValue(value="chat"))])
        ids = []
        offset = None
        while True:
            pts, offset = _client.scroll(
                _collection_name(), scroll_filter=flt, limit=256,
                offset=offset, with_payload=True, with_vectors=False)
            for p in pts:
                ref = str((p.payload or {}).get("ref") or "")
                if ref.startswith(prefix):
                    ids.append(p.id)
            if offset is None:
                break
        if ids:
            _client.delete(_collection_name(), points_selector=ids)
        return len(ids)
    except Exception:  # noqa: BLE001 — temizlik asla silmeyi bozmaz
        return 0


def delete_conv_ts(conv_id: str, ts_values: set[float]) -> int:
    """Mesaj-bazlı temizlik: ``conv_id``'li chat point'lerinden
    payload'undaki ``u_ts``/``a_ts`` değerleri ``ts_values`` içinde
    olanları siler. Tek mesaj silme ve truncate akışları için —
    ref içerik-hash'li olduğundan index'siz eşleşemez, ts kararlı
    tek bağdır."""
    if not conv_id or not ts_values or not _ensure_collection():
        return 0
    try:
        from qdrant_client.models import (  # noqa: PLC0415
            FieldCondition, Filter, MatchValue)
        flt = Filter(must=[
            FieldCondition(key="kind", match=MatchValue(value="chat")),
            FieldCondition(key="conv_id",
                           match=MatchValue(value=conv_id))])
        want = {str(t) for t in ts_values}
        ids = []
        offset = None
        while True:
            pts, offset = _client.scroll(
                _collection_name(), scroll_filter=flt, limit=256,
                offset=offset, with_payload=True, with_vectors=False)
            for p in pts:
                pay = p.payload or {}
                # conv_id'yi de doğrula — filtre zaten kısıtlar ama
                # payload'suz/eski kayıtlar için ikinci hat
                if (str(pay.get("conv_id") or "") == conv_id
                        and (str(pay.get("u_ts") or "") in want
                             or str(pay.get("a_ts") or "") in want)):
                    ids.append(p.id)
            if offset is None:
                break
        if ids:
            _client.delete(_collection_name(), points_selector=ids)
        return len(ids)
    except Exception:  # noqa: BLE001
        return 0


_backfilled_dims: set[int] = set()
_sync_started = False


def sync_memories_async(store, *, limit: int = 1000) -> None:
    """Sohbet yolunu bloklamadan arka planda senkronlar.

    Embed sunucusu ısınırken 53 kayıt × timeout kadar bekleyebilir;
    bu yüzden ilk çağrı daemon thread'e devredilir, sonraki
    çağrılar no-op'tur (idempotent zaten).
    """
    global _sync_started
    if _sync_started:
        return
    _sync_started = True

    def _work() -> None:
        try:
            sync_memories(store, limit=limit)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_work, daemon=True,
                     name="vectormem-sync").start()


def sync_memories(store, *, limit: int = 1000) -> int:
    """MemoryStore'daki tüm kayıtları indekse taşır (idempotent).

    Deterministik point id sayesinde tekrar çalıştırmak güvenli.
    Boyut değişiminde (384→1024) yeni koleksiyon için yeniden koşar —
    her boyut bir kez senkronlanır.
    """
    dim = _detect_dim()
    if dim in _backfilled_dims:
        return 0
    n = 0
    try:
        for e in store.recall(limit=limit):
            if index(e.get("kind", "note"), e.get("content", ""),
                     project_id=e.get("project_id") or "",
                     ref=e.get("id", "")):
                n += 1
    except Exception:  # noqa: BLE001
        pass
    # Tamamen başarısızsa (embed sunucusu henüz ısınmamış) boyutu
    # "senkronlandı" sayma — sonraki çağrıda tekrar dener.
    if n > 0 or not store.recall(limit=1):
        _backfilled_dims.add(dim)
    # Gürültü budaması — boyut başına süreçte bir kez (sync zaten
    # idempotent; eski pytest-fixture birikimini temizler).
    try:
        prune_noise()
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
