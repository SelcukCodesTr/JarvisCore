"""Sohbet digest katmanı — uzun konuşmaların bağlamı şişirmeden
uzun vadeli hafızaya dönüşmesi.

Her ~5 mesajda konuşmanın o segmenti deterministik bir 'sohbet
özeti'ne indirgenir ve vectormem'e ``kind="chat_digest"`` olarak
indekslenir. ``ref`` conv+bucket'a bağlıdır — aynı bucket tekrar
üretilirse upsert aynı point'i günceller, kopya birikmez.

Neden gerekli: ``_persist_chat`` her turu ``kind="chat"`` olarak
zaten indeksliyor ama 1200 karakterlik ham alışverişler uzun
sohbetlerde dağınık kalır; "geçen konuşmada ne istedin / ne oldu"
sorularına digest tek parça cevap verir. ``build_context``'in
mevcut ``_vm.search`` yolu kind filtresi kullanmadığı için bu
kayıtlar ekstra prompt maliyeti olmadan mem_ctx'e düşer.
``relevant_hits`` chat türlerini domain cezasından muaf tutar —
kullanıcının kendi sözleriyle yazılmış digest'ler ceza yiyemez.

LLM çağrısı YOK — digest çıkarımı deterministiktir (alımlı
istek/yanıt çiftleri + sonuç); model yüklemesi gerektirmez.
``backfill()`` eski arşivi geriye dönük indexler
(POST /api/conversations/digest-backfill).
"""

from __future__ import annotations

from typing import Any

_BUCKET = 5           # her 5 mesajda bir digest segmenti
_MAX_DIGEST = 1400    # indeks payload tavanı (index() 2000'e kırpar)
_MAX_PAIRS = 7        # digest'e giren en fazla alım çifti

# Süreç-içi son üretilen bucket — restart'ta bir segment yeniden
# üretilir ama ref determinizmi sayesinde aynı point upsert edilir.
_last_bucket: dict[str, int] = {}


def _seg_digest(conv_id: str, seg: list[dict[str, Any]],
                max_pairs: int = _MAX_PAIRS) -> str:
    """Mesaj segmentinden kompakt Türkçe digest üretir — alımlı
    istek/yanıt çiftleri: 'K: soru → C: sonuç'."""
    pairs: list[str] = []
    cur_q = ""
    for m in seg:
        role = str(m.get("role") or "")
        content = " ".join(str(m.get("content") or "").split())
        if not content:
            continue
        if role == "user":
            if cur_q:
                pairs.append((cur_q[:80], ""))
            cur_q = content[:120]
        elif role == "assistant":
            if cur_q:
                pairs.append((cur_q[:80], content[:110]))
                cur_q = ""
            elif pairs:
                # cevapsız önceki turun devamı — son çifte ekle
                q, _ = pairs[-1]
                pairs[-1] = (q, (pairs[-1][1] + " " + content)[:110])
    if cur_q:
        pairs.append((cur_q[:80], ""))
    lines = []
    for q, a in pairs[-max_pairs:]:
        lines.append(f"K: {q}" + (f" → C: {a}" if a else ""))
    head = (f"Sohbet özeti ({len(seg)} mesaj, {conv_id[:8]}):\n"
            + "\n".join(lines))
    return head[:_MAX_DIGEST]


def _index_digest(conv_id: str, bucket: int, seg: list[dict[str, Any]],
                  project_id: str) -> bool:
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


# Kullanıcı mesajında geçerse 'kalıcı talimat' sayılan işaretler —
# modelin en çok unuttuğu şeyler: yasaklar, kurallar, tercihler.
_INSTR_MARKERS = (
    "yapma", "istemiyorum", "olmasın", "olsun", "şöyle", "böyle",
    "kural", "asla", "mutlaka", "önemli", "dikkat", "hatırla",
    "unatma", "her zaman", "yasak", "izin verme", "sorma",
    "bırakma", "ekleme", "kaldırma", "değiştirme", "seçenek",
    "silme", "yazma", "okuma", "kullanma", "tercih", "demedim",
    "yanlış", "not:", "seç", "bırak",
)


def _fold_tr(s: str) -> str:
    return (s or "").lower().replace("ı", "i").replace("İ", "i")


def _rolling_digest_v2(msgs: list[dict[str, Any]],
                       limit_msgs: int) -> str:
    """Tüm sohbetin özeti — üç bölüm:
    BAŞLANGIÇ (ilk istekler) + KALICI TALİMATLAR (tüm geçmişte
    işaretli kullanıcı mesajları) + SON TURLAR (son çiftler)."""
    users = [m for m in msgs if m.get("role") == "user"]
    parts: list[str] = [f"Sohbet özeti ({len(msgs)} mesaj):"]

    first = []
    for m in users[:3]:
        c = " ".join(str(m.get("content") or "").split())[:110]
        if c:
            first.append(f"K: {c}")
    if first:
        parts.append("BAŞLANGIÇTA: " + " | ".join(first))

    instr: list[str] = []
    seen: set[str] = set()
    for m in reversed(users):
        c = " ".join(str(m.get("content") or "").split())
        low = _fold_tr(c)
        if not any(k in low for k in _INSTR_MARKERS):
            continue
        key = low[:60]
        if key in seen:
            continue
        seen.add(key)
        instr.append("- " + c[:150])
        if len(instr) >= 4:
            break
    if instr:
        parts.append("KALICI TALİMATLAR (bağlayıcı — her istekte "
                     "geçerli):\n" + "\n".join(reversed(instr)))

    tail = _seg_digest("son", msgs[-limit_msgs:], max_pairs=12)
    tail_body = tail.split(":\n", 1)[-1] if ":\n" in tail else tail
    parts.append("SON TURLAR:\n" + tail_body)
    # Bağlam enjeksiyonu indekse gitmez — 1400 yerine 2200 tavan
    # (SON TURLAR'ın kesilmemesi için; ~600 token/tur).
    return "\n".join(parts)[:2200]


def rolling_digest(messages: list[dict[str, Any]],
                   limit_msgs: int = 40) -> str:
    """Tüm sohbetin kompakt özeti — HER TUR bağlama girer.

    ``_rolling_digest_v2`` üç bölüm üretir: BAŞLANGIÇ (ilk
    istekler), KALICI TALİMATLAR (tüm geçmişteki kural/yasak
    mesajları), SON TURLAR (son çiftler). Ham mesajlardan her tur
    yeniden üretilir — compaction'dan bağımsız. Deterministiktir,
    ~1400 karakteri geçmez."""
    msgs = _clean_msgs(messages)
    if len(msgs) < 4:
        return ""
    return _rolling_digest_v2(msgs, limit_msgs)


def _clean_msgs(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in (messages or [])
            if isinstance(m, dict)
            and m.get("role") in ("user", "assistant")
            and str(m.get("content") or "").strip()]


def rollup_if_due(conv_id: str, messages: list[dict[str, Any]],
                  project_id: str = "") -> bool:
    """Konuşma mesaj listesi yeni bir bucket'a geçtiyse digest üretip
    vektör indeksine atar. Üretildiyse True.

    Çağrı yeri: ``_persist_chat`` — assistant mesajı append'inden
    sonra, konuşmanın güncel ``messages`` listesiyle.
    """
    if not conv_id:
        return False
    msgs = _clean_msgs(messages)
    bucket = len(msgs) // _BUCKET
    if bucket < 1 or _last_bucket.get(conv_id) == bucket:
        return False
    _last_bucket[conv_id] = bucket
    seg = msgs[(bucket - 1) * _BUCKET: bucket * _BUCKET]
    if len(seg) < 3:  # çok kısa segment — digest değmez
        return False
    return _index_digest(conv_id, bucket, seg, project_id)


def backfill(conversations_store) -> dict[str, int]:
    """Mevcut tüm konuşmaların digest'lerini geriye dönük üretir.

    ``conversations_store``: ConversationStore (ya da .all_raw()
    veren benzeri). Her konuşmanın her dolu bucket'ı için digest
    indekslenir — ref determinizmi sayesinde tekrar çağrıda
    upsert olur, maliyet tekrarlanmaz. Dönen: {"convs": n,
    "digests": n}.
    """
    convs = conversations_store.all_raw()
    n_conv = n_dig = 0
    for c in convs or []:
        cid = str(c.get("id") or "")
        if not cid:
            continue
        pid = str(c.get("project_id") or "")
        msgs = _clean_msgs(c.get("messages") or [])
        n_bucket = len(msgs) // _BUCKET
        if n_bucket < 1:
            continue
        n_conv += 1
        # _last_bucket işaretini atla — backfill her bucket'ı bir kez
        # üretir; canlı akışla çakışmayı önlemek için bucket'ları
        # doğrudan işler (aynı ref → upsert, güvenli).
        for b in range(1, n_bucket + 1):
            seg = msgs[(b - 1) * _BUCKET: b * _BUCKET]
            if len(seg) < 3:
                continue
            if _index_digest(cid, b, seg, pid):
                n_dig += 1
        _last_bucket[cid] = n_bucket
    return {"convs": n_conv, "digests": n_dig}
