"""Bot köprüsü testleri."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import marjio.core.botbridge as bb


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


def test_token_encrypted_at_rest():
    """DPAPI: diskteki bots.json'da token açık metin durmaz;
    yeniden yüklemede çözülüp by_token çalışır."""
    import json as _json
    bb.add("b", "42:super-secret-token", "1")
    raw = bb.DATA_PATH.read_text(encoding="utf-8")
    assert "super-secret-token" not in raw
    saved = _json.loads(raw)
    tok = saved[0]["token"]
    if sys.platform == "win32":
        assert tok.startswith("dpapi:")
    # bellek içi kayıt hâlâ düz metin — API yüzeyi değişmez
    assert bb.by_token("42:super-secret-token") is not None
    # süreç yeniden başlasa gibi: store'u sıfırla, dosyadan çöz
    bb._store = None
    assert bb.by_token("42:super-secret-token") is not None
    # public() maskeleme şifreli/sacilı fark etmez
    assert bb.list_bots()[0]["token"].startswith("…")


def test_legacy_plaintext_token_still_loads():
    """Eski düz-metin kayıtlar geriye dönük çalışır; ilk _save'de
    şifrelenir."""
    import json as _json
    bb.DATA_PATH.write_text(_json.dumps([{
        "id": "old1", "name": "eski", "token": "7:plain-tok",
        "chat_id": "9", "enabled": True}]), encoding="utf-8")
    bb._store = None
    assert bb.by_token("7:plain-tok") is not None
    bb.set_enabled("old1", False)          # _save tetikler
    raw = bb.DATA_PATH.read_text(encoding="utf-8")
    if sys.platform == "win32":
        assert "plain-tok" not in raw
        assert "dpapi:" in raw


def test_set_conversation():
    r = bb.add("b", "3:t", "9")
    bb.set_conversation(r["bot"]["id"], "conv-1")
    assert bb.by_token("3:t")["conversation_id"] == "conv-1"


def test_parse_update_callback():
    """2.3.0 — inline buton callback_query'si parse edilir."""
    upd = bb.parse_update({"callback_query": {
        "id": "cbq1", "data": "ay:0:ab12",
        "message": {"message_id": 7, "chat": {"id": 123}}}})
    assert upd == {"chat_id": "123",
                   "callback": {"id": "cbq1", "data": "ay:0:ab12",
                                "message_id": 7}}
    # chat'siz callback (inline mesaj) elenir
    assert bb.parse_update({"callback_query": {
        "id": "x", "data": "ay:all"}}) is None


def test_pending_fingerprint():
    """2.3.0 — callback parmak izi kararlı ve duyarlı olmalı."""
    import marjio.server.app  # noqa: F401 — routes.bots döngüsü için önce app
    from marjio.server.routes import bots as br
    item = {"kind": "tool", "tool": "run_command", "desc": "x",
            "reason": "r", "idx": 0}
    assert br._fp_pending(item) == br._fp_pending(dict(item))
    assert br._fp_pending(item) != br._fp_pending({**item, "reason": "y"})
    assert len(br._fp_pending(item)) == 4


def test_parse_update_voice():
    upd = bb.parse_update({"message": {
        "voice": {"file_id": "AwAc", "mime_type": "audio/ogg"},
        "chat": {"id": 55}}})
    assert upd == {"chat_id": "55", "voice": "AwAc",
                   "mime": "audio/ogg"}
    # sesli not metinden önce kontrol edilir — ikisi de yoksa None
    assert bb.parse_update({"message": {
        "chat": {"id": 1}}}) is None


class TestMultiChat:
    def test_add_and_allow_multiple(self):
        r = bb.add("b", "7:t", "111")
        bid = r["bot"]["id"]
        bot = bb.by_token("7:t")
        assert bb.chat_allowed(bot, "111") is True
        assert bb.chat_allowed(bot, "222") is False
        assert bb.add_chat(bid, "222") is True
        bot = bb.by_token("7:t")
        assert bb.chats(bot) == ["111", "222"]
        assert bb.chat_allowed(bot, 222) is True   # int de kabul
        assert bb.add_chat(bid, "222") is True     # mükerrer eklenmez
        assert bb.chats(bb.by_token("7:t")) == ["111", "222"]

    def test_remove_chat_keeps_last(self):
        r = bb.add("b", "8:t", "1")
        bid = r["bot"]["id"]
        bb.add_chat(bid, "2")
        assert bb.remove_chat(bid, "2") is True
        assert bb.chats(bb.by_token("8:t")) == ["1"]
        assert bb.remove_chat(bid, "1") is False   # son chat silinemez
        assert bb.remove_chat(bid, "yok") is False

    def test_per_chat_conversation(self):
        r = bb.add("b", "9:t", "100")
        bid = r["bot"]["id"]
        bb.add_chat(bid, "200")
        bb.set_conversation(bid, "conv-A", "100")
        bb.set_conversation(bid, "conv-B", "200")
        bot = bb.by_token("9:t")
        assert bb.conversation_for(bot, "100") == "conv-A"
        assert bb.conversation_for(bot, "200") == "conv-B"
        # /yeni: yalnızca o chat'in konuşması silinir
        bb.set_conversation(bid, None, "100")
        bot = bb.by_token("9:t")
        assert bb.conversation_for(bot, "100") is None
        assert bb.conversation_for(bot, "200") == "conv-B"

    def test_legacy_record_without_chat_ids(self):
        """Eski kayıtlar (chat_ids alanı yok) tek chat_id ile çalışır."""
        r = bb.add("b", "10:t", "42")
        bot = bb.by_token("10:t")
        del bot["chat_ids"]
        del bot["conversations"]
        bb._save()
        bot = bb.by_token("10:t")
        assert bb.chats(bot) == ["42"]
        assert bb.chat_allowed(bot, "42") is True
        assert bb.chat_allowed(bot, "43") is False
        bb.set_conversation(bot["id"], "c1")
        assert bb.conversation_for(bb.by_token("10:t"), "42") == "c1"
