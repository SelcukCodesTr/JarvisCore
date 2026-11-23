"""Niyet algılaması unit testleri."""
from jarviscore.core.intent import classify, resolve_intent, classify_with_context


def test_classify_coding_words():
    assert classify("bu kodu duzelt") == "plan"
    assert classify("bir kod olustur") == "write_code"
    assert classify("bu modulu düzelt") in ("plan", "debug")
    assert classify("buyuk dosyayi ayir") == "plan"


def test_classify_webserach():
    assert classify("bu konuyla internette araştır yap") == "websearch"
    assert classify("gundemlere gore haber ver") == "websearch"


def test_classify_debug():
    assert classify("run_command hatasi var") == "debug"
    assert classify("calismiyor, bug var") == "debug"


def test_classify_fallback():
    assert classify("merhaba") == "fallback"


def test_context_continue():
    assert resolve_intent("devam", last_intent="plan") == "continue"
    assert resolve_intent("tamam", last_intent="write_code") == "continue"
    # "devam" mesajı doğrudan CONTINUE: bir önceki niyet kalıntısını
    # gereksiz çekemem, burada önemli olan devam kelimesi
    assert resolve_intent("bu uzun, devam edelim", last_intent="debug") == "continue"
    # context yoksa kısa devam → FALLBACK
    assert resolve_intent("devam", last_intent=None) == "fallback"


def test_classify_with_context():
    hist = [{"role": "user", "content": "kodu duzelt"},
            {"role": "assistant", "content": "x", "meta": {"intent": "plan"}}]
    assert classify_with_context("devam", hist) == "continue"
