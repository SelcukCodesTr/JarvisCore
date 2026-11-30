"""_native_probe — disk-cache'li native-tools yetenek probu."""
import json

import pytest

from marjio.server import app as _srv  # noqa: F401 — chat paketini
                                      # başlatmadan _impl_backends
                                      # importu döngüsel olur
from marjio.server.routes.chat import _impl_backends as be


class _FakeLLM:
    def __init__(self, result):
        self.result = result
        self.calls = 0

    def chat(self, msgs, tools=None):
        self.calls += 1
        self.last_tools = tools
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class _FakeJournal:
    def __init__(self, path):
        self.path = path
        self.entries = []

    def append(self, kind, summary="", **kw):
        self.entries.append((kind, summary, kw.get("data")))


class _Rec:
    id = "m1"
    name = "TestModel"
    path = "x.gguf"


@pytest.fixture
def probe_env(tmp_path, monkeypatch):
    jf = tmp_path / "journal.jsonl"
    jf.write_text("", encoding="utf-8")
    j = _FakeJournal(jf)
    monkeypatch.setattr(be, "journal", j)
    monkeypatch.setattr(
        be, "_native_unsupported",
        lambda e: "tool" in e.lower() or "unsupported" in e.lower())
    return j


def _run(monkeypatch, llm):
    monkeypatch.setattr(be, "llm", llm)
    return be._native_probe(_Rec())


def test_probe_ok_cached(probe_env, monkeypatch):
    llm = _FakeLLM({"ok": True, "reply": "pong"})
    assert _run(monkeypatch, llm) is True
    assert llm.calls == 1
    # tools payload gönderildi mi?
    assert llm.last_tools
    # disk cache yazıldı
    cache = json.loads(
        (probe_env.path.parent / "native_probe.json")
        .read_text(encoding="utf-8"))
    assert cache["m1"]["ok"] is True
    # ikinci çağrı cache'ten — llm'e gitmez
    assert _run(monkeypatch, llm) is True
    assert llm.calls == 1


def test_probe_unsupported_false(probe_env, monkeypatch):
    llm = _FakeLLM({"ok": False,
                    "error": "unknown field: tools"})
    assert _run(monkeypatch, llm) is False
    cache = json.loads(
        (probe_env.path.parent / "native_probe.json")
        .read_text(encoding="utf-8"))
    assert cache["m1"]["ok"] is False


def test_probe_ambiguous_returns_none(probe_env, monkeypatch):
    # transport/model hatası — destek hakkında karar verme,
    # cache'e de yazma (lazy yol devralır)
    llm = _FakeLLM({"ok": False, "error": "connection reset"})
    assert _run(monkeypatch, llm) is None
    assert not (probe_env.path.parent / "native_probe.json").exists()


def test_probe_exception_returns_none(probe_env, monkeypatch):
    llm = _FakeLLM(RuntimeError("boom"))
    assert _run(monkeypatch, llm) is None


def test_probe_journaled(probe_env, monkeypatch):
    llm = _FakeLLM({"ok": True, "reply": "pong"})
    _run(monkeypatch, llm)
    assert any(e[1] == "Native-tools probu" for e in probe_env.entries)
