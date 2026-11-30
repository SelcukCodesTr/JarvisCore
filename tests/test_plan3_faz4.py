"""PLAN-3.0 Faz 2.3 + Faz 4 regresyon testleri.

Kapsam: testwatch (test altyapısı tespiti, özetleme, context notu,
pytest içinden çağrı koruması), /neden karar izi komutu ve
persist_chat'in meta.trace yazması.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

import marjio.server.app  # noqa: F401 — bootstrap (diğer testler gibi)


class _FakeConv:
    """ConversationStore'un minimal sahtesi — diske yazmaz."""

    def __init__(self):
        self.msgs = []

    def get(self, cid):
        return {"id": cid, "messages": list(self.msgs)} if cid else None

    def append(self, cid, role, content, meta=None):
        m = {"role": role, "content": content, "ts": time.time()}
        if meta:
            m["meta"] = meta
        self.msgs.append(m)
        return m

    def create(self, **kw):
        return {"id": "c-new"}


class _Noop:
    def observe(self, *a, **k):
        return None

    def index_async(self, *a, **k):
        return None


@pytest.fixture
def impl():
    from marjio.server.routes.chat import _impl
    return _impl


class TestTestwatch:
    def test_has_tests_markers(self, tmp_path):
        from marjio.core import testwatch
        assert not testwatch.has_tests(tmp_path)
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests" / "test_x.py").write_text("x=1")
        assert testwatch.has_tests(tmp_path)

    def test_has_tests_pytest_ini(self, tmp_path):
        from marjio.core import testwatch
        (tmp_path / "pytest.ini").write_text("[pytest]")
        assert testwatch.has_tests(tmp_path)

    def test_detect_command_none_without_tests(self, tmp_path):
        from marjio.core import testwatch
        assert testwatch.detect_command(tmp_path) is None

    def test_detect_command_with_tests(self, tmp_path):
        from marjio.core import testwatch
        (tmp_path / "test_a.py").write_text("def test_a(): pass")
        cmd = testwatch.detect_command(tmp_path)
        assert cmd and "-m" in cmd and "pytest" in cmd

    def test_summarize_counts(self):
        from marjio.core import testwatch
        ok, s = testwatch._summarize(
            0, "...\n===== 10 passed, 2 skipped in 1.2s =====")
        assert ok and "10 geçti" in s and "2 atlandı" in s
        ok, s = testwatch._summarize(
            1, "===== 8 passed, 3 failed in 2.0s =====")
        assert not ok and "3 kaldı" in s

    def test_context_note_fresh_and_stale(self, tmp_path, monkeypatch):
        from marjio.core import testwatch
        store = tmp_path / "last_tests.json"
        monkeypatch.setattr(testwatch, "STORE", store)
        root = tmp_path / "proj"
        root.mkdir()
        k = testwatch._key(root)
        store.write_text(json.dumps({k: {
            "ts": time.time() - 60, "ok": True,
            "summary": "5 geçti", "cmd": "pytest -q"}}),
            encoding="utf-8")
        note = testwatch.context_note(root)
        assert "5 geçti" in note and "test" in note
        # bayat kayıt → not yok
        store.write_text(json.dumps({k: {
            "ts": time.time() - 7200, "ok": True,
            "summary": "5 geçti", "cmd": "pytest -q"}}),
            encoding="utf-8")
        assert testwatch.context_note(root) == ""
        assert testwatch.context_note(None) == ""

    def test_maybe_schedule_blocked_under_pytest(self, tmp_path):
        """Testlerin içinden özyineleme olmasın — pytest modülünde None."""
        from marjio.core import testwatch
        root = tmp_path / "proj"
        (root / "tests").mkdir(parents=True)
        (root / "tests" / "test_x.py").write_text("x=1")
        assert testwatch.maybe_schedule(root) is None

    def test_unittest_fallback_cmd(self, tmp_path):
        from marjio.core import testwatch
        root = tmp_path / "proj"
        (root / "tests").mkdir(parents=True)
        cmd = testwatch._unittest_fallback(root)
        assert "unittest" in cmd and "discover" in cmd and "tests" in cmd

    def test_summarize_first_failure(self):
        from marjio.core import testwatch
        out = ("===== 5 passed, 1 failed in 1.0s =====\n"
               "FAILED tests/test_a.py::test_b - assert 1 == 2\n")
        ok, s = testwatch._summarize(1, out)
        assert not ok and "1 kaldı" in s
        assert "test_a.py::test_b" in s

    def test_summarize_unittest(self):
        from marjio.core import testwatch
        ok, s = testwatch._summarize(0, "...\nOK\n")
        assert ok and "OK" in s
        ok, s = testwatch._summarize(1, "...\nFAILED (failures=2)\n")
        assert not ok and "failures=2" in s

    def test_detect_command_npm_fallback(self, tmp_path, monkeypatch):
        from marjio.core import testwatch
        (tmp_path / "package.json").write_text(json.dumps(
            {"scripts": {"test": "jest"}}), encoding="utf-8")
        monkeypatch.setattr(testwatch.shutil, "which",
                            lambda n: r"C:\tools\npm.cmd" if "npm" in n else None)
        cmd = testwatch.detect_command(tmp_path)
        assert cmd and cmd[0].endswith("npm.cmd") and cmd[1] == "test"

    def test_detect_command_npm_no_test_script(self, tmp_path):
        from marjio.core import testwatch
        (tmp_path / "package.json").write_text(
            json.dumps({"scripts": {"build": "tsc"}}), encoding="utf-8")
        assert testwatch.detect_command(tmp_path) is None

    def test_last_all_sorted(self, tmp_path, monkeypatch):
        from marjio.core import testwatch
        store = tmp_path / "last_tests.json"
        monkeypatch.setattr(testwatch, "STORE", store)
        now = time.time()
        store.write_text(json.dumps({
            "c:\\a": {"ts": now - 100, "ok": True, "summary": "1 geçti"},
            "c:\\b": {"ts": now - 50, "ok": False, "summary": "2 kaldı"},
        }), encoding="utf-8")
        runs = testwatch.last_all()
        assert len(runs) == 2 and runs[0]["summary"] == "2 kaldı"

    def test_suspects_filters_by_root_and_since(self, tmp_path,
                                                monkeypatch):
        """_suspects: kök dışı + since öncesi + since'ı type'ı girmez."""
        import os
        from marjio.core import testwatch
        from marjio.server import app as srv
        root = tmp_path / "proj"
        (root / "src").mkdir(parents=True)
        f1 = root / "src" / "a.py"
        f2 = root / "src" / "b.py"
        f1.write_text("x"); f2.write_text("y")
        outside = tmp_path / "other.py"
        outside.write_text("z")

        class _J:
            def tail(self, n, since=None):
                ents = [
                    {"kind": "file_change", "ts": 99.0,
                     "data": {"path": str(f1)}},          # since<100 → düşer
                    {"kind": "file_change", "ts": 100.0,
                     "data": {"path": str(f1)}},
                    {"kind": "chat", "ts": 101.0, "summary": "x"},
                    {"kind": "file_change", "ts": 102.0,
                     "data": {"path": str(outside)}},      # kök dışı → düşer
                    {"kind": "file_change", "ts": 103.0,
                     "data": {"path": str(f2)}},
                ]
                return [e for e in ents
                        if since is None
                        or float(e.get("ts") or 0) >= since]

        monkeypatch.setattr(srv, "journal", _J())
        s = testwatch._suspects(root, 100.0)
        # en yeni önce, tekil, göreli yol
        assert s == [os.path.normpath(os.path.relpath(f2, root)),
                     os.path.normpath(os.path.relpath(f1, root))]
        # journal yoksa sessizce boş
        monkeypatch.setattr(srv, "journal", None)
        assert testwatch._suspects(root, 100.0) == []

    def test_context_note_shows_suspects(self, tmp_path, monkeypatch):
        from marjio.core import testwatch
        store = tmp_path / "last_tests.json"
        monkeypatch.setattr(testwatch, "STORE", store)
        root = tmp_path / "proj"
        root.mkdir()
        k = testwatch._key(root)
        store.write_text(json.dumps({k: {
            "ts": time.time() - 60, "ok": False,
            "summary": "3 kaldı", "cmd": "pytest -q",
            "suspects": ["src/a.py", "src/b.py"]}}),
            encoding="utf-8")
        note = testwatch.context_note(root)
        assert "3 kaldı" in note and "Şüpheli" in note \
            and "src/a.py" in note


class TestNedenCommand:
    def test_neden_no_conv(self, impl):
        r = impl._tool_reply("/neden")
        assert r is not None and "konuşmaya bağlı değil" in r["reply"]

    def test_neden_empty_conv(self, impl, monkeypatch):
        fake = _FakeConv()
        monkeypatch.setattr(impl, "conversations", fake)
        r = impl._tool_reply("/neden", conv_resolver=lambda: "c1")
        assert "asistan yanıtı yok" in r["reply"]

    def test_neden_shows_trace(self, impl, monkeypatch):
        fake = _FakeConv()
        fake.msgs = [
            {"role": "user", "content": "dosyayı yaz", "ts": 1},
            {"role": "assistant", "content": "yazdım",
             "ts": 2, "meta": {
                 "trace": {"route": "ajan", "intent": None,
                           "model": "qwen", "mode": "serbest",
                           "memories": 2, "sources": 1,
                           "ctx_used": 4000, "ctx_limit": 8192,
                           "tools": ["read_file", "write_file"],
                           "steps": 2},
                 "health": {"level": "warn", "score": 72,
                            "reasons": ["1 doğrulama uyarısı"]},
                 "tools": ["read_file", "write_file"],
                 "run_id": "abc123"}},
        ]
        monkeypatch.setattr(impl, "conversations", fake)
        r = impl._tool_reply("/neden", conv_resolver=lambda: "c1")
        txt = r["reply"]
        assert "karar izi" in txt
        assert "ajan" in txt and "qwen" in txt
        assert "write_file" in txt and "2 anı" in txt
        assert "🟡" in txt and "72" in txt
        assert "abc123" in txt

    def test_neden_fallback_minimal_meta(self, impl, monkeypatch):
        fake = _FakeConv()
        fake.msgs = [{"role": "assistant", "content": "ok", "ts": 1,
                      "meta": {"sources": [{"url": "x"}]}}]
        monkeypatch.setattr(impl, "conversations", fake)
        r = impl._tool_reply("/why", conv_resolver=lambda: "c1")
        assert "karar izi" in r["reply"]


class TestTracePersist:
    def test_persist_writes_trace_meta(self, impl, monkeypatch):
        from marjio.server.schemas import ChatIn
        fake = _FakeConv()
        monkeypatch.setattr(impl, "conversations", fake)
        monkeypatch.setattr(impl, "intent_graph", _Noop())
        monkeypatch.setattr(impl, "journal", _Noop())
        import marjio.core.userprofile as _up
        monkeypatch.setattr(_up, "observe", lambda *a, **k: None)
        import marjio.core.vectormem as _vm
        monkeypatch.setattr(_vm, "index_async", lambda *a, **k: None)
        body = ChatIn(message="merhaba", conversation_id="c1")
        res = {"reply": "selam", "backend": "llama.cpp",
               "conversation_id": "c1",
               "trace": {"route": "model", "tools": []}}
        out = impl._persist_chat(body, res)
        assert out["conversation_id"] == "c1"
        a_msgs = [m for m in fake.msgs if m["role"] == "assistant"]
        assert a_msgs and a_msgs[-1]["meta"]["trace"]["route"] == "model"

    def test_persist_fallback_trace_for_arac(self, impl, monkeypatch):
        from marjio.server.schemas import ChatIn
        fake = _FakeConv()
        monkeypatch.setattr(impl, "conversations", fake)
        monkeypatch.setattr(impl, "intent_graph", _Noop())
        monkeypatch.setattr(impl, "journal", _Noop())
        import marjio.core.userprofile as _up
        monkeypatch.setattr(_up, "observe", lambda *a, **k: None)
        import marjio.core.vectormem as _vm
        monkeypatch.setattr(_vm, "index_async", lambda *a, **k: None)
        body = ChatIn(message="/surum", conversation_id="c1")
        res = {"reply": "v2", "backend": "arac",
               "conversation_id": "c1", "tools": ["x"]}
        impl._persist_chat(body, res)
        a_msgs = [m for m in fake.msgs if m["role"] == "assistant"]
        tr = a_msgs[-1]["meta"]["trace"]
        assert tr["route"] == "arac" and tr["tools"] == ["x"]


class TestNaturalApproval:
    """Saha vakası (2026-11-29): kullanıcı 'onayla' yazınca düz mesaj
    sayıldı → model aracı tekrar çağırdı → aynı işlem için İKİ pending
    oluştu. Doğal dil onay/red yalnızca bekleyen işlem varken işler."""

    def _pend(self, srv):
        srv._pending_tools.append({
            "kind": "reminder",
            "spec": {"text": "test hatirlatma",
                     "schedule": {"type": "daily", "time": "10:00"}},
        })

    def test_onayla_approves_when_pending(self, impl, monkeypatch):
        import marjio.server.app as srv
        self._pend(srv)
        srv.reminders = __import__(
            "marjio.core.reminders", fromlist=["x"]).ReminderStore(
            __import__("pathlib").Path(
                __import__("tempfile").mkdtemp()) / "r.json")
        r = impl._tool_reply("onayla")
        assert "Hatırlatma kuruldu" in r["reply"]
        assert srv._pending_tools == []

    def test_evet_approves_when_pending(self, impl, monkeypatch):
        import marjio.server.app as srv
        self._pend(srv)
        import marjio.server.routes.chat._impl_toolreply as tr
        monkeypatch.setattr(tr, "_approve_pending",
                            lambda: "ONAYLANDI")
        r = impl._tool_reply("evet")
        assert r["reply"] == "ONAYLANDI"

    def test_onayla_without_pending_is_chat(self, impl, monkeypatch):
        import marjio.server.app as srv
        srv._pending_tools = []
        import marjio.server.routes.chat._impl_toolreply as tr
        monkeypatch.setattr(tr, "_approve_pending",
                            lambda: "ONAYLANDI")
        r = impl._tool_reply("onayla")
        assert r is None  # bekleyen yok → normal sohbet akışına düşer

    def test_vazgec_rejects_when_pending(self, impl, monkeypatch):
        import marjio.server.app as srv
        self._pend(srv)
        import marjio.server.routes.chat._impl_toolreply as tr
        monkeypatch.setattr(tr, "_reject_pending",
                            lambda: "REDDEDILDI")
        r = impl._tool_reply("vazgeç")
        assert r["reply"] == "REDDEDILDI"


class TestPendingDedupe:
    """_pending_save aynı çağrıyı iki kez kuyruğa sokmaz — saha
    vakasındaki '2 onaylı işlem' çift denemesinin kök nedeni."""

    def test_duplicate_pending_collapsed(self, tmp_path):
        import marjio.server.app as srv
        srv._pending_tools = [
            {"kind": "reminder", "spec": {"text": "a",
             "schedule": {}}, "_ts": 1.0},
            {"kind": "reminder", "spec": {"text": "a",
             "schedule": {}}, "_ts": 2.0},
        ]
        srv._pending_save()
        assert len(srv._pending_tools) == 1

    def test_distinct_pending_kept(self, tmp_path):
        import marjio.server.app as srv
        srv._pending_tools = [
            {"kind": "reminder", "spec": {"text": "a",
             "schedule": {}}, "_ts": 1.0},
            {"kind": "reminder", "spec": {"text": "b",
             "schedule": {}}, "_ts": 1.0},
        ]
        srv._pending_save()
        assert len(srv._pending_tools) == 2
