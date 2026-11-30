"""convrecall — sohbet digest katmanı testleri.

Kapsam: bucket tetikleme (5 mesaj), dedupe (aynı bucket tekrar
üretmez), digest içeriği (alımlı istek/yanıt çiftleri), vektör
indeksine kind/ref aktarımı, backfill.
"""
from __future__ import annotations

import marjio.server.app  # noqa: F401 — bootstrap


def _msgs(n: int) -> list[dict]:
    out = []
    for i in range(n):
        out.append({"role": "user" if i % 2 == 0 else "assistant",
                    "content": f"mesaj {i} " + "x" * 20})
    return out


class TestRollup:
    def test_bucket_trigger_and_dedupe(self, monkeypatch):
        from marjio.core import convrecall as cr
        calls = []
        import marjio.core.vectormem as vm
        monkeypatch.setattr(vm, "index_async",
                            lambda *a, **k: calls.append((a, k)))
        cid = "conv-test-" + "a" * 8
        assert cr.rollup_if_due(cid, _msgs(4)) is False
        assert cr.rollup_if_due(cid, _msgs(5)) is True
        assert len(calls) == 1
        # aynı bucket tekrar → yeni digest yok
        assert cr.rollup_if_due(cid, _msgs(6)) is False
        assert cr.rollup_if_due(cid, _msgs(9)) is False
        # 10. mesaj → ikinci bucket
        assert cr.rollup_if_due(cid, _msgs(10)) is True
        assert len(calls) == 2
        # ref determinizmi: aynı conv+bucket → aynı ref (kopya yok)
        assert calls[0][1]["ref"] == "digest:%s:1" % cid
        assert calls[1][1]["ref"] == "digest:%s:2" % cid
        assert calls[0][1]["project_id"] == ""

    def test_digest_content(self, monkeypatch):
        from marjio.core import convrecall as cr
        import marjio.core.vectormem as vm
        got = {}
        monkeypatch.setattr(
            vm, "index_async",
            lambda kind, text, **kw: got.update(
                kind=kind, text=text, kw=kw))
        cid = "conv-test-" + "b" * 8
        msgs = _msgs(5)
        msgs[0]["content"] = "roadmap dosyası oluştur"
        msgs[1]["content"] = "Roadmap yazıldı, 3 dosya oluştu."
        assert cr.rollup_if_due(cid, msgs, project_id="proj-123") is True
        assert got["kind"] == "chat_digest"
        assert "roadmap dosyası oluştur" in got["text"]
        assert "3 dosya oluştu" in got["text"]
        assert "K:" in got["text"] and "C:" in got["text"]
        assert got["kw"]["project_id"] == "proj-123"
        assert got["kw"]["extra"]["conv_id"] == cid

    def test_short_segment_skipped(self, monkeypatch):
        from marjio.core import convrecall as cr
        import marjio.core.vectormem as vm
        calls = []
        monkeypatch.setattr(vm, "index_async",
                            lambda *a, **k: calls.append(1))
        # 5 mesaj ama filtre sonrası <3 (boş içerikler)
        msgs = [{"role": "user", "content": "  "},
                {"role": "assistant", "content": ""}] * 3
        cid = "conv-test-" + "c" * 8
        assert cr.rollup_if_due(cid, msgs) is False
        assert calls == []

    def test_empty_conv_id(self):
        from marjio.core import convrecall as cr
        assert cr.rollup_if_due("", _msgs(20)) is False

    def test_backfill(self, monkeypatch):
        """Eski arşiv geriye dönük digest üretir — her dolu bucket."""
        from marjio.core import convrecall as cr
        calls = []
        import marjio.core.vectormem as vm
        monkeypatch.setattr(vm, "index_async",
                            lambda *a, **k: calls.append(k))

        class FakeStore:
            def all_raw(self):
                return [
                    {"id": "conv-old-1", "project_id": "p1",
                     "messages": _msgs(12)},   # 2 bucket
                    {"id": "conv-old-2", "project_id": "",
                     "messages": _msgs(4)},    # 0 bucket (4//5=0)
                    {"id": "conv-old-3", "project_id": "p2",
                     "messages": _msgs(20)},   # 4 bucket
                ]
        out = cr.backfill(FakeStore())
        assert out == {"convs": 2, "digests": 6}
        refs = sorted(k["ref"] for k in calls)
        assert refs[0].startswith("digest:conv-old-1:")
        assert any(r.startswith("digest:conv-old-3:4") for r in refs)


class TestChatKindDomainExempt:
    """relevant_hits — chat/chat_digest domain cezasından muaf."""

    def test_chat_digest_not_penalized(self, monkeypatch):
        from marjio.core import vectormem as vm
        # domain cezası uygulanan düşük örtüşmeli anı — chat_digest
        # muaf, 'memory' kind ceza yer.
        monkeypatch.setattr(vm, "_domain_penalty", lambda q, t: True)
        hits = [
            {"score": 0.6, "kind": "chat_digest",
             "text": "Sohbet özeti: alakasız konu",
             "ref": "d1", "project_id": ""},
            {"score": 0.6, "kind": "memory",
             "text": "alakasız not içeriği",
             "ref": "m1", "project_id": ""},
        ]
        # skor 0.6: eşik 0.5 üstü ama ceza bandı (<=0.725) içinde —
        # ceza yiyen türler düşer, chat_digest muaf kalır.
        monkeypatch.setattr(vm, "min_relevant_score", lambda: 0.5)
        out = vm.relevant_hits(hits, "alakasız sorgu", max_hits=5)
        kinds = {h["kind"] for h in out}
        assert "chat_digest" in kinds
        assert "memory" not in kinds  # ceza hâlâ diğer türlere uygulanır
