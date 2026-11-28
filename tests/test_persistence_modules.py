"""Kalıcılık çekirdek modülleri için regresyon testleri.

Kapsam: conversations (CRUD/geçmiş/başlık), archive (FTS5 arama),
taskqueue (öncelik/bağımlılık/durum), persona (öğrenme + kod sayaçları).
"""
import pytest

from marjio.core.archive import MessageArchive
from marjio.core.conversations import ConversationStore
from marjio.core.persona import PersonaStore
from marjio.core.taskqueue import TaskQueue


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

    def test_auto_title_from_first_message(self, conv):
        c = conv.create()
        conv.append(c["id"], "user", "Python testlerini nasıl çalıştırırım")
        assert "Python" in conv.get(c["id"])["title"]

    def test_append_meta_and_checkpoint_flag(self, conv):
        c = conv.create()
        conv.append(c["id"], "assistant", "yarım kaldı",
                   meta={"checkpoint": "uzun görev"})
        item = next(i for i in conv.list() if i["id"] == c["id"])
        assert item["has_checkpoint"] is True
        conv.append(c["id"], "assistant", "bitti")
        item = next(i for i in conv.list() if i["id"] == c["id"])
        assert item["has_checkpoint"] is False

    def test_ensure_for_message_creates(self, conv):
        c = conv.ensure_for_message("ilk mesaj", project_id="p9")
        assert c["messages"][0]["content"] == "ilk mesaj"
        assert conv.get(c["id"])["project_id"] == "p9"

    def test_update_message(self, conv):
        c = conv.create()
        conv.append(c["id"], "user", "eski")
        assert conv.update_message(c["id"], 0, "yeni")
        assert conv.get(c["id"])["messages"][0]["content"] == "yeni"
        assert not conv.update_message(c["id"], 99, "x")
        assert not conv.update_message("yok", 0, "x")

    def test_delete_message(self, conv):
        c = conv.create()
        conv.append(c["id"], "user", "m0")
        conv.append(c["id"], "assistant", "r0")
        conv.append(c["id"], "user", "m1")
        assert conv.delete_message(c["id"], 1)
        assert [m["content"] for m in
                conv.get(c["id"])["messages"]] == ["m0", "m1"]
        assert not conv.delete_message(c["id"], 9)
        assert not conv.delete_message(c["id"], -1)
        assert not conv.delete_message("yok", 0)

    def test_list_last_msg_preview(self, conv):
        c = conv.create()
        conv.append(c["id"], "user", "ilk soru")
        conv.append(c["id"], "assistant", "uzun cevap " * 20)
        item = next(i for i in conv.list() if i["id"] == c["id"])
        assert item["last_msg"]["role"] == "assistant"
        assert item["last_msg"]["text"].startswith("uzun cevap")
        assert len(item["last_msg"]["text"]) <= 80

    def test_truncate_keeps_prefix(self, conv):
        c = conv.create()
        for i in range(5):
            conv.append(c["id"], "user" if i % 2 == 0 else "assistant",
                        f"m{i}")
        # upto=2 → m0,m1,m2 kalır; m3,m4 silinir
        assert conv.truncate(c["id"], 2) == 2
        msgs = conv.get(c["id"])["messages"]
        assert [m["content"] for m in msgs] == ["m0", "m1", "m2"]
        # sınır durumları
        assert conv.truncate(c["id"], 99) == 0      # zaten sonda
        assert conv.truncate(c["id"], -5) == 2      # 0'a kenetlenir
        assert conv.truncate("yok", 0) is None
        empty = conv.create()
        assert conv.truncate(empty["id"], 0) == 0

    def test_set_pin(self, conv):
        c = conv.create()
        assert conv.set_pin(c["id"], "önemli mesaj") == ["önemli mesaj"]
        # tekrar pin aynı metni ikinci kez eklemez
        pins = conv.set_pin(c["id"], "önemli mesaj")
        assert pins == ["önemli mesaj"]
        pins = conv.set_pin(c["id"], "önemli mesaj", on=False)
        assert pins == []
        # 4000 karakter sınırı
        pins = conv.set_pin(c["id"], "x" * 5000)
        assert pins == ["x" * 4000]
        # sınır durumları
        assert conv.set_pin("yok", "t") is None
        c2 = conv.create()
        assert conv.set_pin(c2["id"], "") == []

    def test_set_pin_cap_50(self, conv):
        c = conv.create()
        for i in range(60):
            conv.set_pin(c["id"], f"m{i}")
        pins = conv.get(c["id"])["pins"]
        assert len(pins) == 50
        assert pins[0] == "m10"          # en eskiler düştü
        assert pins[-1] == "m59"

    def test_branch_copies_prefix(self, conv):
        c = conv.create("ana")
        conv.append(c["id"], "user", "m1")
        conv.append(c["id"], "assistant", "r1")
        conv.append(c["id"], "user", "m2")
        b = conv.branch(c["id"], upto=1)
        assert b is not None and b["id"] != c["id"]
        msgs = conv.get(b["id"])["messages"]
        assert len(msgs) == 2
        assert "⑂" in b["title"]
        assert conv.branch("yok", 0) is None

    def test_export_import_roundtrip(self, conv):
        c = conv.create("dışa")
        conv.append(c["id"], "user", "merhaba")
        conv.append(c["id"], "assistant", "selam")
        raw = conv.all_raw()
        n = conv.import_items(raw)
        assert n == 1
        imported = [x for x in conv.list() if x["title"] == "dışa"]
        assert len(imported) == 2  # orijinal + içe aktarılan

    def test_summary_get_set(self, conv):
        c = conv.create()
        conv.set_summary(c["id"], "özet metni")
        assert conv.get_summary(c["id"]) == "özet metni"
        assert conv.get_summary("yok") == ""

    def test_message_cap_200(self, conv):
        c = conv.create()
        for i in range(210):
            conv.append(c["id"], "user", f"m{i}")
        msgs = conv.get(c["id"])["messages"]
        assert len(msgs) == 200
        assert msgs[-1]["content"] == "m209"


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

    def test_ad_junk_not_learned(self, persona):
        # K1 - 'Adim ne?' -> ad: ne cozenseli; stopword/cop degerler reddedilir
        assert persona.learn_from_exchange("Adım ne?", "sorun sordun.") == 0
        assert persona.learn_from_exchange(
            "Adım tamamlandı", "tamamlandı gibi oldu.") == 0

    def test_ad_valid_name_learned(self, persona):
        n = persona.learn_from_exchange("Adım Kullanici", "Kullanici.")
        assert n == 1
        assert any(e.get("kind") == "ad" and "selçuk" in e["text"].lower()
                   for e in persona.entries(scope="user"))

    def test_cleanup_junk_removes_ad_garbage(self, persona):
        persona.learn("user", "ad", "ad: ne", source="chat")
        persona.learn("user", "ad", "ad: planın net çıkar", source="chat")
        removed = persona.cleanup_junk()
        assert removed >= 2
        assert not any(e.get("kind") == "ad" for e in persona.entries())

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
