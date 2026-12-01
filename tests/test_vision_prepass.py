"""Vision pre-pass — VL modeli yalnızca görsel analizi yapar,
ajan döngüsü kod modelinde kalır (VL-8B tool-call faciası regresyonu)."""
import pytest

from marjio.server import app as _srv  # noqa: F401 — chat paketini
                                      # başlatmadan _impl_backends
                                      # importu döngüsel olur
from marjio.server.routes.chat import _impl_backends as be


class _FakeLLM:
    def __init__(self, ens_ok=True, chat_result=None):
        self.ens_ok = ens_ok
        self.chat_result = chat_result or {"ok": True, "reply": "kedi"}
        self.ens_calls = []
        self.chat_msgs = None

    def ensure_model(self, path, **kw):
        self.ens_calls.append((path, kw))
        return {"ok": self.ens_ok,
                "error": "" if self.ens_ok else "boom"}

    def chat(self, msgs, **kw):
        self.chat_msgs = msgs
        return self.chat_result


class _FakeJournal:
    def __init__(self):
        self.entries = []

    def append(self, kind, summary="", **kw):
        self.entries.append((kind, summary))


class _Rec:
    id = "vl1"
    name = "Qwen3VL-8B"
    path = "E:/models/vl.gguf"
    ctx_size = 0


@pytest.fixture
def env(tmp_path, monkeypatch):
    j = _FakeJournal()
    monkeypatch.setattr(be, "journal", j)
    monkeypatch.setattr(be, "_activity", lambda *a, **k: None)
    monkeypatch.setattr(be, "_activity_done", lambda *a, **k: None)
    monkeypatch.setattr(
        be, "_load_args",
        lambda path, ctx_override=None: {
            "n_gpu_layers": -1, "ctx_size": 8192,
            "extra_args": ["--mmproj", "x"]})
    return j


def test_inject_strips_image_parts(env):
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": "bunu kullan"},
        {"type": "image_url", "image_url": {"url": "data:..."}},
    ]}]
    be._inject_vision_text(msgs, "görsel: kedi", "VL")
    c = msgs[0]["content"]
    assert isinstance(c, str)
    assert "bunu kullan" in c
    assert "image_url" not in c
    assert "görsel: kedi" in c
    assert "VL" in c


def test_inject_plain_string(env):
    msgs = [{"role": "user", "content": "merhaba"}]
    be._inject_vision_text(msgs, "analiz", "VL")
    assert "merhaba" in msgs[0]["content"]
    assert "analiz" in msgs[0]["content"]


def test_prepass_happy(env, monkeypatch):
    llm = _FakeLLM()
    monkeypatch.setattr(be, "llm", llm)
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": "bu görsel ne?"},
        {"type": "image_url", "image_url": {"url": "data:..."}},
    ]}]
    out = be._vision_prepass(_Rec(), msgs)
    assert out == "kedi"
    # VL'e yalnızca son user mesajı gitti (tarih yok)
    assert len(llm.chat_msgs) == 2
    assert llm.chat_msgs[0]["role"] == "system"
    assert llm.chat_msgs[1]["role"] == "user"
    # ensure_model mmproj'lu extra_args ile çağrıldı
    assert llm.ens_calls[0][1]["extra_args"] == ["--mmproj", "x"]


def test_prepass_load_fail(env, monkeypatch):
    monkeypatch.setattr(be, "llm", _FakeLLM(ens_ok=False))
    out = be._vision_prepass(_Rec(), [{"role": "user",
                                       "content": "x"}])
    assert out == ""


def test_prepass_chat_fail(env, monkeypatch):
    monkeypatch.setattr(be, "llm",
                        _FakeLLM(chat_result={"ok": False,
                                              "error": "timeout"}))
    out = be._vision_prepass(_Rec(), [{"role": "user",
                                       "content": "x"}])
    assert out == ""


def test_prepass_no_user_msg(env, monkeypatch):
    monkeypatch.setattr(be, "llm", _FakeLLM())
    assert be._vision_prepass(_Rec(), []) == ""
