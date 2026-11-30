"""vectormem.relevant_hits — Faz 2 bellek alaka filtresi.

Semantic (bge-m3) modda eşik 0.55, hashing fallback'te 0.1;
dedup + exclude_refs + dosya-tokeni örtüşme esnekliği test edilir.
"""
import pytest

from marjio.core import vectormem as vm


def _hit(score, text, ref="r1", **kw):
    return {"id": ref, "score": score, "kind": "note",
            "text": text, "ref": ref,
            "project_id": kw.get("project_id", "")}


@pytest.fixture
def semantic(monkeypatch):
    monkeypatch.setattr(vm, "_dim", 1024)
    return vm


@pytest.fixture
def hashing(monkeypatch):
    monkeypatch.setattr(vm, "_dim", vm._FALLBACK_DIM)
    return vm


class TestThresholds:
    def test_semantic_drops_noise_band(self, semantic):
        """0.52 bandındaki pytest-gürültüsü elenir."""
        hits = [_hit(0.52, "pytest fixture notu"),
                _hit(0.61, "mail gönderme kararı")]
        rel = vm.relevant_hits(hits, "hava nasıl")
        assert [h["text"] for h in rel] == ["mail gönderme kararı"]

    def test_hash_mode_keeps_low_scores(self, hashing):
        hits = [_hit(0.15, "eski not"), _hit(0.05, "çok alakasız")]
        rel = vm.relevant_hits(hits, "herhangi bir soru")
        assert len(rel) == 1 and rel[0]["score"] == 0.15

    def test_boundary_score_exclusive(self, semantic):
        """score <= eşik elenir; eşik üstü kalır."""
        hits = [_hit(0.55, "tam eşik"), _hit(0.551, "az üstü"),
                _hit(0.60, "üstü")]
        rel = vm.relevant_hits(hits, "soru")
        assert [h["text"] for h in rel] == ["az üstü", "üstü"]


class TestDedupAndExclude:
    def test_duplicate_texts_collapse(self, semantic):
        hits = [_hit(0.61, "gizli not"),
                _hit(0.60, "gizli not"),
                _hit(0.59, "gizli not")]
        rel = vm.relevant_hits(hits, "not")
        assert len(rel) == 1

    def test_exclude_refs(self, semantic):
        hits = [_hit(0.61, "zaten recall'da", ref="a"),
                _hit(0.60, "yeni anı", ref="b")]
        rel = vm.relevant_hits(hits, "soru", exclude_refs={"a"})
        assert [h["ref"] for h in rel] == ["b"]

    def test_max_hits(self, semantic):
        hits = [_hit(0.61 - i * 0.01, f"anı {i}") for i in range(6)]
        rel = vm.relevant_hits(hits, "soru", max_hits=3)
        assert len(rel) == 3


class TestEntityOverlap:
    def test_file_token_relaxes_threshold(self, semantic):
        """Sorguda dosya adı geçiyorsa 0.45-0.55 bandı da kabul."""
        hits = [_hit(0.50, "toplanti.md için alınan karar"),
                _hit(0.52, "alakasız pytest notu")]
        rel = vm.relevant_hits(hits, "toplanti.md'deki hatayı düzelt")
        texts = [h["text"] for h in rel]
        assert "toplanti.md için alınan karar" in texts
        assert "alakasız pytest notu" not in texts

    def test_common_words_do_not_relax(self, semantic):
        """'dosya' gibi sık kelimeler eşiği gevşetmez."""
        hits = [_hit(0.52, "dosya ile ilgili eski not")]
        rel = vm.relevant_hits(hits, "dosya oluştur lütfen")
        assert rel == []


class TestDeleteChat:
    """Sohbet silme → 'chat:<cid>:*' vektör yetimleri temizlenir."""

    class _P:
        def __init__(self, pid, ref):
            self.id = pid
            self.payload = {"kind": "chat", "ref": ref}

    def test_deletes_only_matching_conv(self, monkeypatch):
        monkeypatch.setattr(vm, "_ensure_collection", lambda: True)
        monkeypatch.setattr(vm, "_collection_name",
                            lambda: "jc_vectors_d1024")
        points = [self._P("p1", "chat:abc123:h1"),
                  self._P("p2", "chat:abc123:h2"),
                  self._P("p3", "chat:xyz999:h3"),
                  self._P("p4", "tool:deadbeef")]
        deleted = []

        class FakeClient:
            def scroll(self, *a, **k):
                return points, None

            def delete(self, coll, points_selector):
                deleted.extend(points_selector)

        monkeypatch.setattr(vm, "_client", FakeClient())
        n = vm.delete_chat("abc123")
        assert n == 2
        assert set(deleted) == {"p1", "p2"}

    def test_no_client_returns_zero(self, monkeypatch):
        monkeypatch.setattr(vm, "_ensure_collection", lambda: False)
        assert vm.delete_chat("abc123") == 0


class TestDeleteConvTs:
    """Mesaj-bazlı temizlik — ts ile eşleşen chat point'leri silinir."""

    class _P:
        def __init__(self, pid, payload):
            self.id = pid
            self.payload = payload

    def test_ts_match_deletes_pair(self, monkeypatch):
        monkeypatch.setattr(vm, "_ensure_collection", lambda: True)
        monkeypatch.setattr(vm, "_collection_name",
                            lambda: "jc_vectors_d1024")
        points = [
            self._P("p1", {"kind": "chat", "conv_id": "c1",
                           "u_ts": "111.0", "a_ts": "112.0"}),
            self._P("p2", {"kind": "chat", "conv_id": "c1",
                           "u_ts": "113.0", "a_ts": "114.0"}),
            self._P("p3", {"kind": "chat", "conv_id": "c2",
                           "u_ts": "111.0", "a_ts": "112.0"}),
        ]
        deleted = []

        class FakeClient:
            def scroll(self, *a, **k):
                return points, None

            def delete(self, coll, points_selector):
                deleted.extend(points_selector)

        monkeypatch.setattr(vm, "_client", FakeClient())
        # c1'in 111.0 ts'li mesajı silindi → p1 gider, p2 kalır;
        # conv_id filtresi sayesinde c2'deki aynı ts'li p3 de kalır
        n = vm.delete_conv_ts("c1", {111.0})
        assert n == 1
        assert deleted == ["p1"]


class TestForgetByTag:
    def test_removes_tagged_entries(self, tmp_path):
        from marjio.core.memory import MemoryStore
        ms = MemoryStore(tmp_path / "m.json")
        e1 = ms.remember("p1", "note", "sohbet notu",
                         source="chat", tags=["conv:c1"])
        e2 = ms.remember("p1", "decision", "karar notu")
        n = ms.forget_by_tag("conv:c1")
        assert n == 1
        ids = {e["id"] for e in ms.recall("p1", limit=50)}
        assert e1["id"] not in ids and e2["id"] in ids

    def test_no_match_returns_zero(self, tmp_path):
        from marjio.core.memory import MemoryStore
        ms = MemoryStore(tmp_path / "m.json")
        ms.remember("p1", "note", "not", tags=["conv:c1"])
        assert ms.forget_by_tag("conv:yok") == 0


class TestNoiseFilter:
    """Gürültü/anlamsız-anı süzgeci — pytest fixture projeleri, ölü
    proje kökleri ve test-id'li girdiler bağlamı kirletiyordu."""

    def test_pytest_path_is_noise(self):
        assert vm.is_noise_entry(
            "decision",
            r"Proje kökü: C:\Users\x\AppData\Local\Temp\pytest-9"
            r"\test_x0\proje (sınıf: normal)", "467e8b8f21a8")

    def test_short_test_pid_is_noise(self):
        assert vm.is_noise_entry("note", "gizli not", "P")
        assert vm.is_noise_entry("preference", "kod stili tr", "p1")

    def test_dead_project_root_is_noise(self, tmp_path):
        dead = str(tmp_path / "yok-boyle-dizin-12345")
        assert vm.is_noise_entry(
            "decision", f"Proje kökü: {dead} (sınıf: normal)", "abc123def456")

    def test_live_project_root_not_noise(self):
        # tmp_path pytest'in Temp\\pytest-* ağacı altında olduğundan
        # kendisi gürültü sayılır — var olan gerçek bir dizin kullan.
        from pathlib import Path
        live = Path(__file__).resolve().parents[1]
        assert live.is_dir()
        assert not vm.is_noise_entry(
            "decision", f"Proje kökü: {live} (sınıf: normal)",
            "abc123def456")

    def test_normal_memory_not_noise(self):
        assert not vm.is_noise_entry(
            "decision", "Proje kökü: demo (sınıf: normal)", "abc123def456")
        assert not vm.is_noise_entry(
            "note", "kullanıcı python seviyor", "467e8b8f21a8")

    def test_noise_hit_needs_higher_score(self, semantic):
        """İndekslenmiş eski gürültü bile yüksek eşik ister — 0.9
        bandında bile elenir (semantic eşik 0.55 × 1.8 = 0.99)."""
        hits = [_hit(0.90, "pytest fixture notu",
                     project_id="P"),
                _hit(0.70, "gerçek anı", ref="r2")]
        # project_id='P' → is_noise → eşik 0.99 → 0.90 elenir
        hits[0]["project_id"] = "P"
        hits[0]["kind"] = "note"
        rel = vm.relevant_hits(hits, "soru")
        assert [h["ref"] for h in rel] == ["r2"]


class TestDomainPenalty:
    """Leksikal örtüşmesiz anılar orta-bant skorda elenir —
    'isbank finans engeli' anısının web-site sohbetine düşmesi
    saha şikayetiydi."""

    Q = "kişisel web sitesi portföy sayfası nasıl görünür olsun"

    def test_unrelated_domain_mid_band_dropped(self, semantic):
        hits = [_hit(0.70, "isbank finans engeli nedeniyle işlem "
                          "yapılamadı, ekstre bekleniyor")]
        assert vm.relevant_hits(hits, self.Q) == []

    def test_strong_semantic_still_passes(self, semantic):
        hits = [_hit(0.85, "isbank finans engeli nedeniyle işlem "
                          "yapılamadı, ekstre bekleniyor")]
        assert [h["ref"] for h in vm.relevant_hits(hits, self.Q)] == ["r1"]

    def test_lexical_overlap_no_penalty(self, semantic):
        hits = [_hit(0.60, "portföy sayfası kişisel web sitesi "
                          "için hazırlanmıştı")]
        assert [h["ref"] for h in vm.relevant_hits(hits, self.Q)] == ["r1"]

    def test_short_query_no_penalty(self, semantic):
        hits = [_hit(0.60, "isbank finans engeli nedeniyle işlem "
                          "yapılamadı")]
        assert [h["ref"] for h in vm.relevant_hits(hits, "soru")] == ["r1"]

    def test_domain_penalty_helper(self):
        assert vm._domain_penalty(
            self.Q, "isbank finans engeli nedeniyle işlem yapılamadı") == 1.0
        assert vm._domain_penalty(
            self.Q, "portföy sayfası kişisel web sitesi için") == 0.0
        # Kısa sorgu (≤2 içerik kelimesi) kararsız → ceza yok
        assert vm._domain_penalty("roadmap", "isbank finans engeli") == 0.0
