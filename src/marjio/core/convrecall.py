"""Sohbet digest katmanı — uzun konuşmaların bağlamı şişirmeden
uzun vadeli hafızaya dönüşmesi.

Her ~10 mesajda konuşmanın o segmenti deterministik bir 'sohbet
özeti'ne indirgenir ve vectormem'e ``kind="chat_digest"`` olarak
indekslenir. ``ref`` conv+bucket'a bağlıdır — aynı bucket tekrar
üretilirse upsert aynı point'i günceller, kopya birikmez.

Neden gerekli: ``_persist_chat`` her turu ``kind="chat"`` olarak
zaten indeksliyor ama 1200 karakterlik ham alışverişler uzun
sohbetlerde dağınık kalır; "geçen konuşmada ne istedin / ne oldu"
sorularına digest tek parça cevap verir. ``build_context``'in
mevcut ``_vm.search`` yolu kind filtresi kullanmadığı için bu
kayıtlar ekstra prompt maliyeti olmadan mem_ctx'e düşer.

LLM çağrısı YOK — digest çıkarımı deterministiktir (istek listesi +
sonuç özeti); model yüklemesi gerektirmez, her persist'te ucuzdur.
"""

from __future__ import annotations

from typing import Any

_BUCKET = 10          # her 10 mesajda bir digest segmenti
_MAX_DIGEST = 1400    # indeks payload tavanı (index() 2000'e kırpar)

# Süreç-içi son üretilen bucket — restart'ta bir segment yeniden
# üretilir ama ref determinizmi sayesinde aynı point upsert edilir.
_last_bucket: dict[str, int] = {}


def _seg_digest(conv_id: str, seg: list[dict[str, Any]]) -> str:
    """Mesaj segmentinden kompakt Türkçe digest üretir."""
    asks: list[str] = []
    last_a = ""
    for m in seg:
        role = str(m.get("role") or "")
        content = " ".join(str(m.get("content") or "").split())
        if not content:
            continue
        if role == "user":
            asks.append(content[:90])
        elif role == "assistant":
            last_a = content[:220]
    asks = asks[-6:]
    head = (f"Sohbet özeti ({len(seg)} mesaj, {conv_id[:8]}): "
            f"kullanıcı istekleri — " + " | ".join(asks)
            if asks else f"Sohbet özeti ({len(seg)} mesaj): ")
    if last_a:
        head += f"; son durum: {last_a}"
    return head[:_MAX_DIGEST]


def rollup_if_due(conv_id: str, messages: list[dict[str, Any]],
                  project_id: str = "") -> bool:
    """Konuşma mesaj listesi yeni bir bucket'a geçtiyse digest üretip
    vektör indeksine atar. Üretildiyse True.

    Çağrı yeri: ``_persist_chat`` — assistant mesajı append'inden
    sonra, konuşmanın güncel ``messages`` listesiyle.
    """
    if not conv_id:
        return False
    msgs = [m for m in (messages or [])
            if isinstance(m, dict)
            and m.get("role") in ("user", "assistant")
            and str(m.get("content") or "").strip()]
    bucket = len(msgs) // _BUCKET
    if bucket < 1 or _last_bucket.get(conv_id) == bucket:
        return False
    _last_bucket[conv_id] = bucket
    seg = msgs[(bucket - 1) * _BUCKET: bucket * _BUCKET]
    if len(seg) < 4:  # çok kısa segment — digest değmez
        return False
    text = _seg_digest(conv_id, seg)
    try:
        from marjio.core import vectormem as _vm  # noqa: PLC0415
        _vm.index_async(
            "chat_digest", text,
            project_id=project_id or "",
            ref=f"digest:{conv_id}:{bucket}",
            extra={"conv_id": conv_id,
                   "bucket": str(bucket)})
        # Proje sohbetlerinde digest ayrıca proje hafızasına da
        # düşer — memory.recall/vectormem sync üzerinden görünür.
        if project_id:
            try:
                from marjio.core import memory as _mem  # noqa: PLC0415
                _mem.remember(
                    project_id, "summary",
                    "Sohbet özeti: " + text[:600],
                    source="conv-digest",
                    tags=[f"conv:{conv_id}"])
            except Exception:  # noqa: BLE001
                pass
        return True
    except Exception:  # noqa: BLE001 — indeksleme asla akışı bozmaz
        return False
