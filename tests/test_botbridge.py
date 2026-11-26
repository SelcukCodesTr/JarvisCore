"""Bot köprüsü testleri."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import jarviscore.core.botbridge as bb


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(bb, "DATA_PATH", tmp_path / "bots.json")
    bb._store = None
    yield
    bb._store = None


def test_add_and_list():
    r = bb.add("testbot", "123456:ABCdef", "555")
    assert r["ok"] and r["bot"]["chat_id"] == "555"
    bots = bb.list_bots()
    assert len(bots) == 1 and bots[0]["token"].startswith("…")
    assert "ABCdef" in bots[0]["token"][-10:] or bots[0]["token"].endswith("ABCdef")


def test_add_rejects_bad_token():
    assert bb.add("x", "not-a-token", "1")["ok"] is False
    assert bb.add("x", "", "1")["ok"] is False


def test_duplicate_token_rejected():
    bb.add("a", "1:tok", "1")
    assert bb.add("b", "1:tok", "2")["ok"] is False


def test_by_token_and_toggle():
    r = bb.add("b", "9:xyz", "42")
    bid = r["bot"]["id"]
    bot = bb.by_token("9:xyz")
    assert bot and bot["enabled"] is True
    assert bb.set_enabled(bid, False) is True
    assert bb.by_token("9:xyz")["enabled"] is False


def test_remove():
    r = bb.add("b", "5:t", "7")
    assert bb.remove(r["bot"]["id"]) is True
    assert bb.remove(r["bot"]["id"]) is False
    assert bb.list_bots() == []


def test_parse_update():
    upd = bb.parse_update({"message": {
        "text": "merhaba", "chat": {"id": 123}}})
    assert upd == {"chat_id": "123", "text": "merhaba"}
    # fotoğraf/komutsuz mesaj elenir
    assert bb.parse_update({"message": {"photo": [], "chat": {"id": 1}}}) is None
    assert bb.parse_update({"message": {"text": "  ", "chat": {"id": 1}}}) is None
    assert bb.parse_update({}) is None


def test_set_conversation():
    r = bb.add("b", "3:t", "9")
    bb.set_conversation(r["bot"]["id"], "conv-1")
    assert bb.by_token("3:t")["conversation_id"] == "conv-1"


def test_parse_update_voice():
    upd = bb.parse_update({"message": {
        "voice": {"file_id": "AwAc", "mime_type": "audio/ogg"},
        "chat": {"id": 55}}})
    assert upd == {"chat_id": "55", "voice": "AwAc",
                   "mime": "audio/ogg"}
    # sesli not metinden önce kontrol edilir — ikisi de yoksa None
    assert bb.parse_update({"message": {
        "chat": {"id": 1}}}) is None
