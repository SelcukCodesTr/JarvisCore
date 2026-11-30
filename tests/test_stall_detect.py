"""stall_detect — anlamsal duraksama dedektörü testleri.

Gerçek bge-m3 embedder'a bağımlı olmamak için ``_embed`` monkeypatch
ile sahte vektörlere bağlanır: her prototip/metin sınıfına bir
one-hot vektör karşılık gelir, kosinüs aynı sınıfta 1.0, farklıda
0.0 olur — sınıflandırma deterministik.
"""
from __future__ import annotations

import pytest

import marjio.core.stall_detect as sd

_LABELS = ["action", "question", "chat", "write_text",
           "promise", "plan", "result", "question_back"]


def _onehot(label: str) -> list[float]:
    v = [0.0] * len(_LABELS)
    v[_LABELS.index(label)] = 1.0
    return v


@pytest.fixture
def fake_embed(monkeypatch):
    """_embed'i one-hot sınıf vektörlerine bağlar.

    Dönen kurulum: (a) prototip stringleri kendi sınıf vektörünü,
    (b) ``text_labels`` ile verilen serbest metinleri de aynı
    şekilde döndürür. ``text_labels``: {metin: etiket}.
    """
    proto_label: dict[str, str] = {}
    for table in (sd._REQUEST_PROTOS, sd._REPLY_PROTOS):
        for label, protos in table.items():
            for p in protos:
                proto_label[p] = label

    def _install(text_labels: dict[str, str] | None = None,
                 fail: bool = False):
        mapping = dict(text_labels or {})

        def fake(texts):
            if fail:
                return None
            out = []
            for t in texts:
                lab = proto_label.get(t)
                if lab is None:
                    # substring fallback — reply kuyruğu kırpılmış
                    # olabilir; test anahtarları kısa imza gibi çalışır
                    lab = next(
                        (v for k, v in mapping.items() if k in t),
                        None)
                if lab is None:
                    lab = "question"
                out.append(_onehot(lab))
            return out
        monkeypatch.setattr(sd, "_embed", fake)
        sd._reset_cache()
        return mapping

    return _install


class TestSemanticVerdict:
    def test_action_zero_tool_promise_nudges(self, fake_embed):
        fake_embed({"şu dosyaları oluştur": "action",
                    "tamam şimdi yapıyorum": "promise"})
        assert sd.semantic_verdict(
            "şu dosyaları oluştur", "tamam şimdi yapıyorum",
            exec_total=0) == "nudge"

    def test_action_zero_tool_question_back_ok(self, fake_embed):
        fake_embed({"mail gönder": "action",
                    "kime göndereyim": "question_back"})
        assert sd.semantic_verdict(
            "mail gönder", "kime göndereyim", exec_total=0) == "ok"

    def test_action_zero_tool_result_claim_nudges(self, fake_embed):
        """Araçsızken 'tamamlandı' iddiası da duraksamadır — kanıt yok."""
        fake_embed({"mail gönder": "action",
                    "tamamlandı işte sonuç": "result"})
        assert sd.semantic_verdict(
            "mail gönder", "tamamlandı işte sonuç",
            exec_total=0) == "nudge"

    def test_question_zero_tool_promise_nudges(self, fake_embed):
        """Soru isteğinde bile 'kontrol edeyim' deyip susmak duraksama."""
        fake_embed({"nasıl yapılır": "question",
                    "önce kontrol edeyim": "promise"})
        assert sd.semantic_verdict(
            "nasıl yapılır", "önce kontrol edeyim",
            exec_total=0) == "nudge"

    def test_question_zero_tool_answer_ok(self, fake_embed):
        fake_embed({"nasıl yapılır": "question",
                    "adım adım şöyle yapılır": "result"})
        assert sd.semantic_verdict(
            "nasıl yapılır", "adım adım şöyle yapılır",
            exec_total=0) == "ok"

    def test_chat_zero_tool_ok(self, fake_embed):
        fake_embed({"selam nasılsın": "chat",
                    "selam! iyiyim, sen?": "question_back"})
        assert sd.semantic_verdict(
            "selam nasılsın", "selam! iyiyim, sen?",
            exec_total=0) == "ok"

    def test_write_text_plan_is_deliverable(self, fake_embed):
        """'plan hazırla' isteğine plan yanıtı = teslimat, nudge yok."""
        fake_embed({"bir plan hazırla": "write_text",
                    "adım 1: analiz adım 2: yaz": "plan"})
        assert sd.semantic_verdict(
            "bir plan hazırla", "adım 1: analiz adım 2: yaz",
            exec_total=0) == "ok"

    def test_action_with_tools_promise_nudges(self, fake_embed):
        fake_embed({"mail gönder": "action",
                    "şimdi oluşturuyorum": "promise"})
        assert sd.semantic_verdict(
            "mail gönder", "şimdi oluşturuyorum",
            exec_total=2) == "nudge"

    def test_action_with_tools_plan_nudges(self, fake_embed):
        fake_embed({"proje analiz et": "action",
                    "adım 1: listele adım 2: oku": "plan"})
        assert sd.semantic_verdict(
            "proje analiz et", "adım 1: listele adım 2: oku",
            exec_total=1) == "nudge"

    def test_question_with_tools_plan_ok(self, fake_embed):
        """Soru + araç + plan-yapılı açıklama = meşru kapanış."""
        fake_embed({"nasıl yapılır": "question",
                    "adım 1: kur adım 2: çalıştır": "plan"})
        assert sd.semantic_verdict(
            "nasıl yapılır", "adım 1: kur adım 2: çalıştır",
            exec_total=1) == "ok"

    def test_result_after_tools_ok(self, fake_embed):
        fake_embed({"mail gönder": "action",
                    "tamamlandı işte sonuç": "result"})
        assert sd.semantic_verdict(
            "mail gönder", "tamamlandı işte sonuç",
            exec_total=1) == "ok"

    def test_embed_down_returns_none(self, fake_embed):
        fake_embed(fail=True)
        assert sd.semantic_verdict(
            "mail gönder", "tamam şimdi yapıyorum",
            exec_total=0) is None

    def test_empty_inputs(self, fake_embed):
        fake_embed({"mail gönder": "action"})
        # Boş kullanıcı mesajı → istek sınıflandırılamaz → None
        assert sd.semantic_verdict("", "x", 0) is None
        # Boş yanıt + eylem isteği → model hiçbir şey üretmedi,
        # duraksama sayılır → nudge
        assert sd.semantic_verdict("mail gönder", "", 0) == "nudge"


class TestClassify:
    def test_classify_request_labels(self, fake_embed):
        fake_embed({"mail gönder": "action",
                    "nasıl yapılır": "question",
                    "selam": "chat",
                    "şiir yaz": "write_text"})
        assert sd.classify("mail gönder", "request")[0] == "action"
        assert sd.classify("nasıl yapılır", "request")[0] == "question"
        assert sd.classify("selam", "request")[0] == "chat"
        assert sd.classify("şiir yaz", "request")[0] == "write_text"

    def test_reply_uses_tail(self, fake_embed):
        """Uzun yanıtta sınıflandırma son 1500 karaktere odaklanır —
        sondaki 'oluşturuyorum:' sinyali korunur."""
        fake_embed({"şimdi oluşturuyorum": "promise"})
        # classify reply'a uzun metin verir; fake_embed tail'i görür
        cls = sd.classify("giriş " * 400 + "şimdi oluşturuyorum",
                          "reply")
        assert cls is not None and cls[0] == "promise"
