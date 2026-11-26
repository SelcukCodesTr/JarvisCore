"""Harici entegrasyon endpoint'leri — litellm/instructor, turkishnlp, qdrant.

Dört opsiyonel paket için durum + ince kullanım uçları. Paketler
kurulu değilse ilgili uçlar 503 yerine boş/None sonuç döner — ana
uygulama akışı asla bunlara bağımlı değildir.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from jarviscore.core import extllm, subagents, turkish_nlp, vectormem

router = APIRouter()


@router.get("/api/subagents")
def subagents_list() -> dict:
    """Swarm alt görevlerine atanabilen rol profilleri."""
    return {"profiles": subagents.listing()}


@router.get("/api/integrations/status")
def integrations_status() -> dict:
    """Dört entegrasyonun kurulum/erişilebilirlik durumu."""
    return {
        "litellm_instructor": extllm.status(),
        "turkishnlp": turkish_nlp.status(),
        "vectormem": vectormem.status(),
    }


class SegmentIn(BaseModel):
    text: str


@router.post("/api/turkish/segment")
def turkish_segment(body: SegmentIn) -> dict:
    """Bitişik Türkçe metni kelimelere ayırır (turkishnlp)."""
    words = turkish_nlp.segment_words(body.text)
    return {"words": words, "available": words is not None}


@router.post("/api/turkish/syllabify")
def turkish_syllabify(body: SegmentIn) -> dict:
    """Metni hecelere böler (turkishnlp)."""
    syl = turkish_nlp.syllabify(body.text)
    return {"syllables": syl, "available": syl is not None}


@router.post("/api/turkish/ensure-data")
def turkish_ensure_data() -> dict:
    """turkishnlp kelime verisini indirir (ilk seferde ağ gerekir)."""
    ok = turkish_nlp.ensure_data()
    return {"ok": ok, "error": turkish_nlp.load_error()}


class VectorIndexIn(BaseModel):
    kind: str = "note"
    text: str
    project_id: str = ""
    ref: str = ""


@router.post("/api/vectormem/index")
def vector_index(body: VectorIndexIn) -> dict:
    """Metni vektör hafızasına ekler (bellek/arama için)."""
    rid = vectormem.index(body.kind, body.text,
                          project_id=body.project_id, ref=body.ref)
    return {"id": rid, "indexed": rid is not None}


class VectorSearchIn(BaseModel):
    query: str
    k: int = 5
    kind: str | None = None
    project_id: str | None = None


@router.post("/api/vectormem/search")
def vector_search(body: VectorSearchIn) -> dict:
    """Vektör hafızasında benzer kayıt arar."""
    return {"results": vectormem.search(
        body.query, k=body.k, kind=body.kind, project_id=body.project_id)}


class ExtCompleteIn(BaseModel):
    model: str
    messages: list[dict[str, Any]]
    api_base: str | None = None
    api_key: str | None = None
    max_tokens: int = 1024
    temperature: float = 0.3


@router.post("/api/extllm/complete")
def extllm_complete(body: ExtCompleteIn) -> dict:
    """LiteLLM üzerinden harici model tamamlama.

    ``model`` litellm dizgisi ("openai/gpt-4o-mini", "openai/<yerel-model>"
    + api_base=http://localhost:8080/v1 gibi). Ana sohbet akışını
    etkilemez; açıkça çağrılır.
    """
    try:
        text = extllm.complete(
            body.model, body.messages, api_base=body.api_base,
            api_key=body.api_key, max_tokens=body.max_tokens,
            temperature=body.temperature)
        return {"text": text, "ok": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300]}
