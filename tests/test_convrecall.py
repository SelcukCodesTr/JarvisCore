"""convrecall — sohbet digest katmanı testleri.

Kapsam: bucket tetikleme (10 mesaj), dedupe (aynı bucket tekrar
üretmez), digest içeriği (istek listesi + son durum), vektör
indeksine kind/ref aktarımı.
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
        assert cr.rollup_if_due(cid, _msgs(9)) is False
        assert cr.rollup_if_due(cid, _msgs(10)) is True
        assert len(calls) == 1
        # aynı bucket tekrar → yeni digest yok
        assert cr.rollup_if_due(cid, _msgs(11)) is False
        assert cr.rollup_if_due(cid, _msgs(19)) is False
        # 20. mesaj → ikinci bucket
        assert cr.rollup_if_due(cid, _msgs(20)) is True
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
        msgs = _msgs(10)
        msgs[0]["content"] = "roadmap dosyası oluştur"
        msgs[-1]["content"] = "Roadmap tamamlandı, 3 dosya yazıldı."
        assert cr.rollup_if_due(cid, msgs, project_id="proj-123") is True
        assert got["kind"] == "chat_digest"
        assert "roadmap dosyası oluştur" in got["text"]
        assert "3 dosya yazıldı" in got["text"]
        assert got["kw"]["project_id"] == "proj-123"
        assert got["kw"]["extra"]["conv_id"] == cid

    def test_short_segment_skipped(self, monkeypatch):
        from marjio.core import convrecall as cr
        import marjio.core.vectormem as vm
        calls = []
        monkeypatch.setattr(vm, "index_async",
                            lambda *a, **k: calls.append(1))
        # 10 mesaj ama segment filtre sonrası <4 (boş içerikler)
        msgs = [{"role": "user", "content": "  "},
                {"role": "assistant", "content": ""}] * 6
        cid = "conv-test-" + "c" * 8
        assert cr.rollup_if_due(cid, msgs) is False
        assert calls == []

    def test_empty_conv_id(self):
        from marjio.core import convrecall as cr
        assert cr.rollup_if_due("", _msgs(20)) is False
