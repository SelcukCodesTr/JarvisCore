"""P7 — tekrarlanan istek → komut önerisi testleri.

Depo ve endpoint'ler tmp_path'e bağlanır; gerçek ``data/`` dosyalarına
yazılmaz.
"""
import json
import time
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from jarviscore.core.intentsuggest import (
    HITS_THRESHOLD,
    SNOOZE_SECONDS,
    IntentSuggestionStore,
    normalize,
)

INTENT = "durum raporu al"


@pytest.fixture
def store(tmp_path):
    return IntentSuggestionStore(tmp_path / "intent_suggestions.json")


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Gerçek app + izole veri deposu, journal ve customtools."""
    import jarviscore.server.app as srv
    from jarviscore.core import customtools
    from jarviscore.core.intentsuggest import store as singleton
    from jarviscore.core.journal import Journal
    from jarviscore.server.routes.intentsuggest import router

    # Parent router'ı zaten bağlamış olabilir — tekrar ekleme.
    # Bu sürüm FastAPI include_router'ı _IncludedRouter olarak geciktirir.
    paths = set()
    for route in srv.app.routes:
        path = getattr(route, "path", None)
        if path:
            paths.add(path)
        original = getattr(route, "original_router", None)
        if original is not None:
            paths.update(getattr(r, "path", None)
                         for r in getattr(original, "routes", []))
    if "/api/intent-suggestions" not in paths:
        srv.app.include_router(router)

    monkeypatch.setattr(srv, "DATA", tmp_path)
    monkeypatch.setattr(singleton, "_explicit_path",
                        tmp_path / "intent_suggestions.json")
    monkeypatch.setattr(customtools, "STORE", tmp_path / "custom_tools.json")
    j = Journal(tmp_path / "journal.jsonl")
    monkeypatch.setattr(srv, "journal", j)
    client = TestClient(srv.app)
    return client, j, tmp_path


# ------------------------------------------------------------------ core

def test_normalize_turkish_fold_and_punctuation():
    assert normalize("  Merhaba,   DÜNYA! ") == "merhaba dünya"
    assert normalize("İSTANBUL'da  test") == "istanbul da test"
    assert normalize("IŞIK") == "işik"
    assert normalize("ISIRAR") == "isirar"   # Türkçe I varyantları → i
    assert normalize("ısrar") == "israr"
    assert normalize("İki   kez") == "iki kez"
    assert normalize("İki kez") == normalize("Iki kez") == normalize("ıki kez")
    assert normalize("A" * 200) == "a" * 120


def test_normalized_key_merges_turkish_i_variants(store):
    first = store.observe("İki kez aynı istek")
    store.observe("iki kez aynı istek")
    store.observe("Iki kez aynı istek")
    fourth = store.observe("ıki kez aynı istek")
    assert first["hits"] == 1
    assert fourth["hits"] == 4
    assert len(store.all()) == 1


def test_short_and_greeting_intents_ignored(store):
    assert store.observe("ab") is None
    assert store.observe("merhaba") is None
    assert store.observe("  ") is None
    assert store.all() == []


def test_hits_threshold_and_no_repeat_suggestion(store):
    base = 1_000_000.0
    store.observe(INTENT, now=base)
    assert store.should_suggest(INTENT, now=base) is False
    rec = store.observe(INTENT, now=base + 1)
    assert rec["hits"] == HITS_THRESHOLD
    assert rec["status"] == "suggested"
    assert store.should_suggest(INTENT, now=base + 1) is True

    text = store.suggest(INTENT, now=base + 2)
    assert text == ("Aynı isteği 2 kez yaptın. "
                    "Bunu bir komut olarak kaydetmemi ister misin?")
    # Aynı öneri hemen tekrar sunulmaz.
    assert store.should_suggest(INTENT, now=base + 3) is False
    assert store.suggest(INTENT, now=base + 3) is None
    # 10 dk sonra yeniden önerilebilir (suggest base+2'de yapıldı).
    assert store.should_suggest(INTENT, now=base + 603) is True


def test_confirmation_needs_recent_suggestion(store):
    base = 2_000_000.0
    store.observe(INTENT, now=base)
    store.observe(INTENT, now=base + 1)
    # Öneri sunulmadı → çıplak "evet" bağlamızız.
    assert store.is_valid_confirmation(INTENT, "evet", now=base + 2) == "need_context"
    assert store.is_valid_confirmation(INTENT, "merhaba", now=base + 2) is None

    store.suggest(INTENT, now=base + 3)
    assert store.is_valid_confirmation(INTENT, "evet", now=base + 4) == "accept"
    assert store.is_valid_confirmation(INTENT, "Kabul ediyorum", now=base + 4) == "accept"
    assert store.is_valid_confirmation(INTENT, "olur", now=base + 4) == "accept"
    # 10 dk penceresi doldu.
    assert store.is_valid_confirmation(INTENT, "evet", now=base + 604) == "need_context"


def test_reject_anytime_and_30_day_snooze(store):
    base = 3_000_000.0
    store.observe(INTENT, now=base)
    store.observe(INTENT, now=base + 1)
    store.suggest(INTENT, now=base + 2)
    assert store.is_valid_confirmation(INTENT, "Hayır, sustur", now=base + 3) == "reject"

    rec = store.confirm(INTENT, accepted=False, now=base + 3)
    assert rec["status"] == "rejected"
    assert rec["snooze_until"] == base + 3 + SNOOZE_SECONDS
    # Susturma varken öneri yok.
    store.observe(INTENT, now=base + 60)
    assert store.should_suggest(INTENT, now=base + 60) is False
    # Açık red, öneri/sunum bağlamı olmadan da geçerli.
    assert store.is_valid_confirmation(INTENT, "30 gün sustur",
                                       now=base + 9_000) == "reject"
    # Süre dolunca yeniden öğrenme.
    later = base + SNOOZE_SECONDS + 10
    store.observe(INTENT, now=later)
    store.observe(INTENT, now=later + 1)
    assert store.should_suggest(INTENT, now=later + 1) is True


def test_accept_pending_and_resolve(store, tmp_path):
    store.observe(INTENT)
    store.observe(INTENT)
    store.suggest(INTENT)
    assert len(store.pending()) == 1
    assert store.pending()[0]["status"] == "suggested"

    rec = store.confirm(INTENT, accepted=True)
    assert rec["status"] == "accepted"
    assert rec["snooze_until"] == 0.0
    assert store.pending() == []

    assert store.resolve(INTENT) is True
    assert store.all() == []
    assert store.resolve(INTENT) is False


def test_corrupt_file_and_atomic_write(tmp_path):
    path = tmp_path / "intent_suggestions.json"
    path.write_text("{bozuk json", encoding="utf-8")
    store = IntentSuggestionStore(path)
    assert store.all() == []
    store.observe("bozuk dosya sonrası kayıt")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["items"]
    assert not (tmp_path / "intent_suggestions.json.tmp").exists()


def test_tool_id_attached_for_undo(store):
    store.observe(INTENT)
    store.observe(INTENT)
    store.attach_tool(INTENT, "abc123")
    assert store.get(INTENT)["tool_id"] == "abc123"


# -------------------------------------------------------------- endpoints

def test_endpoint_observe_list_suggest(client):
    api, _, _ = client
    first = api.post("/api/intent-suggestions/observe", json={"intent": INTENT})
    assert first.status_code == 200
    assert first.json()["hits"] == 1
    api.post("/api/intent-suggestions/observe", json={"intent": INTENT})

    listing = api.get("/api/intent-suggestions")
    assert listing.status_code == 200
    assert len(listing.json()["items"]) == 1
    assert len(listing.json()["pending"]) == 1

    sug = api.post("/api/intent-suggestions/suggest", json={"intent": INTENT})
    assert sug.json()["suggest"] is True
    assert "komut olarak kaydetmemi ister misin" in sug.json()["text"]
    assert api.post("/api/intent-suggestions/suggest",
                    json={"intent": INTENT}).json()["suggest"] is False


def test_endpoint_accept_registers_journals_and_undo(client):
    api, journal, tmp_path = client
    from jarviscore.core import customtools

    api.post("/api/intent-suggestions/observe", json={"intent": INTENT})
    api.post("/api/intent-suggestions/observe", json={"intent": INTENT})
    api.post("/api/intent-suggestions/suggest", json={"intent": INTENT})

    res = api.post("/api/intent-suggestions/confirm",
                   json={"intent": INTENT, "text": "evet"})
    assert res.status_code == 200
    assert res.json()["result"] == "accept"
    assert res.json()["registered"] is True

    tools = customtools.list_tools()
    assert len(tools) == 1
    assert tools[0]["command"] == INTENT
    assert any(e["summary"] == "Komut kaydedildi"
               and e["data"].get("tool_id") == tools[0]["id"]
               for e in journal.tail(20))

    deleted = api.delete(
        f"/api/intent-suggestions/{quote(INTENT)}")
    assert deleted.status_code == 200
    assert deleted.json()["record_removed"] is True
    assert deleted.json()["tool_removed"] is True
    assert customtools.list_tools() == []
    assert api.get("/api/intent-suggestions").json()["items"] == []


def test_endpoint_need_context_and_reject(client):
    api, _, _ = client
    api.post("/api/intent-suggestions/observe", json={"intent": INTENT})
    api.post("/api/intent-suggestions/observe", json={"intent": INTENT})
    # Öneri yapılmadan "evet" → bağlam ister.
    res = api.post("/api/intent-suggestions/confirm",
                   json={"intent": INTENT, "text": "evet"})
    assert res.json()["result"] == "need_context"
    assert res.json()["registered"] is False

    api.post("/api/intent-suggestions/suggest", json={"intent": INTENT})
    res = api.post("/api/intent-suggestions/confirm",
                   json={"intent": INTENT, "text": "Hayır, vazgeç"})
    assert res.json()["result"] == "reject"
    rec = next(i for i in api.get("/api/intent-suggestions").json()["items"]
               if i["key"] == normalize(INTENT))
    assert rec["status"] == "rejected"
    assert rec["snooze_until"] > time.time()


def test_endpoint_input_validation(client):
    api, _, _ = client
    assert api.post("/api/intent-suggestions/observe",
                    json={"intent": "   "}).status_code == 400
    ignored = api.post("/api/intent-suggestions/observe",
                       json={"intent": "merhaba"})
    assert ignored.json()["ignored"] is True
    assert api.post("/api/intent-suggestions/confirm",
                    json={"intent": INTENT, "text": " "}).status_code == 400
    long_intent = "x" * 900
    rec = api.post("/api/intent-suggestions/observe",
                   json={"intent": long_intent}).json()
    assert rec["hits"] == 1
    assert len(rec["intent"]) <= 120
