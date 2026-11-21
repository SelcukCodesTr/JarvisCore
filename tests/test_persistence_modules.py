"""Kalıcılık çekirdek modülleri için regresyon testleri.

Kapsam: conversations (CRUD/geçmiş/başlık), archive (FTS5 arama),
taskqueue (öncelik/bağımlılık/durum), persona (öğrenme + kod sayaçları).
"""
import pytest

from jarviscore.core.archive import MessageArchive
from jarviscore.core.conversations import ConversationStore
from jarviscore.core.persona import PersonaStore
from jarviscore.core.taskqueue import TaskQueue


@pytest.fixture()
def conv(tmp_path):
    return ConversationStore(tmp_path / "convs.json")


@pytest.fixture()
def arch(tmp_path):
    return MessageArchive(tmp_path / "msg.db")


@pytest.fixture()
def tq(tmp_path):
    return TaskQueue(tmp_path / "tasks.json")


@pytest.fixture()
def persona(tmp_path):
    return PersonaStore(tmp_path / "persona.json")


class TestConversations:
    def test_create_and_append(self, conv):
        c = conv.create("test")
        assert c["id"] and c["title"] == "test"
        conv.append(c["id"], "user", "merhaba")
        conv.append(c["id"], "assistant", "selam")
        got = conv.get(c["id"])
        assert len(got["messages"]) == 2
        assert got["messages"][0]["role"] == "user"

    def test_append_missing_conv_returns_none(self, conv):
        assert conv.append("yok", "user", "x") is None

    def test_history_last_n(self, conv):
        c = conv.create()
        for i in range(15):
            conv.append(c["id"], "user", f"m{i}")
            conv.append(c["id"], "assistant", f"r{i}")
        h = conv.history(c["id"], limit=4)
        assert len(h) <= 8  # limit = tur sayısı (2 mesaj/tur)
        assert "r14" in str(h[-1])

    def test_rename_delete(self, conv):
        c = conv.create()
        assert conv.rename(c["id"], "yeni ad")
        assert conv.get(c["id"])["title"] == "yeni ad"
        assert conv.delete(c["id"])
        assert conv.get(c["id"]) is None

    def test_project_id_preserved(self, conv):
        c = conv.create(project_id="p1")
        assert conv.get(c["id"])["project_id"] == "p1"

    def test_persistence_roundtrip(self, tmp_path):
        p = tmp_path / "c.json"
        s1 = ConversationStore(p)
        c = s1.create("kalıcı")
        s1.append(c["id"], "user", "veri")
        s2 = ConversationStore(p)
        assert s2.get(c["id"])["messages"][0]["content"] == "veri"


class TestArchive:
    def test_add_and_search(self, arch):
        arch.add("conv1", "user", "python ile dosya oku")
        arch.add("conv1", "assistant", "read_file aracını kullan")
        hits = arch.search("dosya")
        assert hits, "FTS araması sonuç döndürmedi"

    def test_search_no_match(self, arch):
        arch.add("c", "user", "merhaba dünya")
        assert arch.search("zzzznadir") == []


class TestTaskQueue:
    def test_enqueue_and_next(self, tq):
        t = tq.enqueue("video", {"p": 1})
        assert t["status"] == "queued"
        nxt = tq.next_queued()
        assert nxt["id"] == t["id"]
        tq.mark_running(t["id"])
        assert tq.get(t["id"])["status"] == "running"

    def test_priority_order(self, tq):
        tq.enqueue("video", {}, priority=1)
        t2 = tq.enqueue("video", {}, priority=9)
        assert tq.next_queued()["id"] == t2["id"]  # büyük sayı önce

    def test_finish_fail(self, tq):
        t = tq.enqueue("video", {})
        tq.mark_running(t["id"])
        tq.finish(t["id"], {"out": "x.mp4"})
        assert tq.get(t["id"])["status"] == "done"

    def test_cancel(self, tq):
        t = tq.enqueue("video", {})
        tq.cancel(t["id"])
        assert tq.get(t["id"])["status"] == "cancelled"
        assert tq.next_queued() is None

    def test_depends_on_blocks(self, tq):
        parent = tq.enqueue("video", {})
        child = tq.enqueue("video", {}, depends_on=parent["id"])
        assert tq.next_queued()["id"] == parent["id"]
        tq.finish(parent["id"])
        assert tq.next_queued()["id"] == child["id"]


class TestPersona:
    def test_learn_user_fact(self, persona):
        assert persona.learn("user", "fact", "adım Kullanici",
                             source="test")
        entries = persona.entries(scope="user")
        assert any("Kullanici" in e["text"] for e in entries)

    def test_learn_dedup(self, persona):
        persona.learn("user", "fact", "aynı bilgi")
        persona.learn("user", "fact", "aynı bilgi")
        # dedup: ikinci çağrı yeni kayıt açmaz, 'seen' artar
        entries = persona.entries(scope="user")
        assert len(entries) == 1
        assert entries[0].get("seen") == 2

    def test_code_delta_cumulative(self, persona):
        persona.note_code_delta(added=10, removed=3)
        persona.note_code_delta(added=5, removed=1)
        st = persona._load().get("code_stats", {})
        assert st.get("added") == 15
        assert st.get("removed") == 4

    def test_loc_peak_never_decreases(self, persona):
        assert persona.note_loc(1000) == 1000
        assert persona.note_loc(500) == 1000
        assert persona.note_loc(2000) == 2000
        assert persona._load()["loc_peak"] == 2000

    def test_learn_from_exchange_fact(self, persona):
        n = persona.learn_from_exchange(
            "bunu hatırla: doğum günüm 12 mart", "anladım")
        assert n >= 1
        assert any("12 mart" in e["text"]
                   for e in persona.entries(scope="user"))
