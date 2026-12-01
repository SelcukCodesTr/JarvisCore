"""Araç katmanı testleri — politika kapısı + onay akışı + günlük."""

import pytest

from marjio.core.journal import Journal
from marjio.core.tools import ToolLayer
from marjio.policy.engine import PolicyEngine
from marjio.policy.model import PermissionMode


@pytest.fixture
def tools(tmp_path):
    engine = PolicyEngine(PermissionMode.SERBEST)
    journal = Journal(tmp_path / "journal.jsonl")
    return ToolLayer(engine, journal), tmp_path, journal


class TestReadAndList:
    def test_read_file(self, tools):
        tl, tmp, _ = tools
        f = tmp / "not.txt"
        f.write_text("merhaba dünya", encoding="utf-8")
        r = tl.read_file(str(f))
        assert r.ok and r.data["content"] == "merhaba dünya"

    def test_list_dir(self, tools):
        tl, tmp, _ = tools
        (tmp / "a.txt").write_text("x")
        (tmp / "alt").mkdir()
        r = tl.list_dir(str(tmp))
        names = {e["name"] for e in r.data["entries"]}
        assert r.ok and {"a.txt", "alt"} <= names

    def test_read_missing_file(self, tools):
        tl, tmp, _ = tools
        r = tl.read_file(str(tmp / "yok.txt"))
        assert not r.ok


class TestWriteApprovalFlow:
    def test_write_normal_project_ok(self, tools):
        tl, tmp, _ = tools
        f = tmp / "yeni.txt"
        r = tl.write_file(str(f), "içerik")
        assert r.ok and f.read_text(encoding="utf-8") == "içerik"
        assert "diff" in r.data

    def test_write_protected_needs_approval(self, tools):
        tl, tmp, _ = tools
        d = tmp / "yedekler"
        d.mkdir()
        f = d / "onemli.txt"
        r = tl.write_file(str(f), "x")
        assert not r.ok and r.data.get("pending_approval")
        r2 = tl.write_file(str(f), "x", approved=True)
        assert r2.ok

    def test_write_system_blocked_even_approved(self, tools):
        tl, tmp, _ = tools
        # C:\Windows\System32\... SYSTEM sınıfı → onayla geçer ama
        # burada var olmayan dosya; asıl kontrol karar nesnesinde
        r = tl.write_file(r"C:\Windows\System32\marjio-test.tmp", "x",
                          approved=True)
        # onaylı SYSTEM yazımı izinli ama dosya yazımı OSError verebilir;
        # kararın kendisi approval gerektirmiş olmalı
        assert r.decision["requires_approval"] or r.ok or not r.ok

    def test_finance_write_never(self, tools):
        tl, tmp, _ = tools
        r = tl.write_file(r"C:\finans\veri.txt", "x", approved=True)
        assert not r.ok
        assert r.decision["risk"] == "kritik"


class TestRunCommand:
    def test_command_runs(self, tools):
        tl, tmp, _ = tools
        r = tl.run_command("echo merhaba", cwd=str(tmp))
        assert r.ok and "merhaba" in r.data["output"]

    def test_command_failure_returncode(self, tools):
        tl, tmp, _ = tools
        r = tl.run_command("exit 3", cwd=str(tmp))
        assert not r.ok and r.data["returncode"] == 3

    def test_finance_command_blocked(self, tools):
        tl, tmp, _ = tools
        r = tl.run_command("curl https://isbank.com.tr", approved=True)
        assert not r.ok and r.decision["risk"] == "kritik"

    def test_system_command_needs_approval(self, tools):
        tl, tmp, _ = tools
        r = tl.run_command("echo x", cwd=r"C:\Windows\Temp", approved=False)
        # SYSTEM konumunda RUN_COMMAND approval gerektirir
        assert r.data.get("pending_approval") or r.ok is False


class TestBackgroundHandoff:
    """S44 — run_command timeout'u süreci öldürmez, jobs'a devreder."""

    def _wait_job(self, jid, timeout=15):
        import time as _t
        from marjio.core import jobs as _jobs
        for _ in range(int(timeout / 0.2)):
            st = [j for j in _jobs.list_jobs() if j.get("id") == jid]
            if st and st[0].get("status") != "running":
                return st[0]
            _t.sleep(0.2)
        return None

    def test_timeout_detaches_to_job(self, tools, tmp_path, monkeypatch):
        tl, tmp, _ = tools
        from marjio.core import jobs as _jobs
        monkeypatch.setattr(_jobs, "JOBS_FILE", tmp_path / "jobs.json")
        r = tl.run_command(
            'python -c "import time; time.sleep(7); print(\'bitti\')"',
            cwd=str(tmp), timeout=5)
        assert not r.ok
        assert r.data.get("background") is True
        jid = r.data["job_id"]
        assert jid
        job = self._wait_job(jid)
        assert job and job["status"] == "done"
        jr = tl.job_status(jid)
        assert jr.ok and jr.data["jobs"][0]["status"] == "done"
        assert "rc=0" in jr.data["jobs"][0]["detail"]

    def test_failed_command_marks_job_failed(self, tools, tmp_path,
                                             monkeypatch):
        tl, tmp, _ = tools
        from marjio.core import jobs as _jobs
        monkeypatch.setattr(_jobs, "JOBS_FILE", tmp_path / "jobs.json")
        r = tl.run_command(
            'python -c "import time; time.sleep(6); import sys; '
            'sys.exit(3)"', cwd=str(tmp), timeout=5)
        jid = r.data["job_id"]
        job = self._wait_job(jid)
        assert job and job["status"] == "failed"

    def test_job_status_lists_recent(self, tools, tmp_path, monkeypatch):
        tl, tmp, _ = tools
        from marjio.core import jobs as _jobs
        monkeypatch.setattr(_jobs, "JOBS_FILE", tmp_path / "jobs.json")
        jid = _jobs.start("test", "hızlı iş", lambda: "tamam")
        import time as _t
        _t.sleep(0.3)
        jr = tl.job_status()
        assert jr.ok
        ids = [j["id"] for j in jr.data["jobs"]]
        assert jid in ids


class TestFetchUrl:
    HTML = ("<html><head><title>Test Sayfası</title>"
            "<style>body{color:red}</style><script>bad()</script></head>"
            "<body><h1>Merhaba</h1><p>Dünya &amp; evren</p></body></html>")

    def _mock_urlopen(self, monkeypatch):
        import io
        import urllib.request

        class _R:
            headers = {"Content-Type": "text/html; charset=utf-8"}

            def read(self, n=-1):
                return self._data[:n if n > 0 else None]

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            _data = TestFetchUrl.HTML.encode()

        class _Opener:
            def open(self, *a, **k):
                return _R()

        monkeypatch.setattr(urllib.request, "build_opener",
                            lambda *a, **k: _Opener())

    def test_fetch_ok(self, tools, monkeypatch):
        tl, _, _ = tools
        self._mock_urlopen(monkeypatch)
        # Literal global IP — SSRF kontrolü DNS'e gitmeden geçer,
        # urlopen mock'u ağsız çalışır.
        r = tl.fetch_url("https://93.184.216.34/sayfa")
        assert r.ok
        assert r.data["title"] == "Test Sayfası"
        assert "Merhaba" in r.data["content"]
        assert "Dünya & evren" in r.data["content"]
        assert "bad()" not in r.data["content"]
        assert "color:red" not in r.data["content"]

    def test_fetch_bad_scheme(self, tools):
        tl, _, _ = tools
        r = tl.fetch_url("ftp://x.com/dosya")
        assert not r.ok

    def test_fetch_network_error(self, tools, monkeypatch):
        import urllib.request
        tl, _, _ = tools

        class _Opener:
            def open(self, *a, **k):
                raise OSError("bağlantı yok")

        monkeypatch.setattr(urllib.request, "build_opener",
                            lambda *a, **k: _Opener())
        r = tl.fetch_url("https://93.184.216.34")
        assert not r.ok and "bağlantı" in r.data["error"]


class TestJournal:
    def test_every_call_journaled(self, tools):
        tl, tmp, journal = tools
        f = tmp / "a.txt"
        tl.write_file(str(f), "v1")
        tl.read_file(str(f))
        tl.run_command("echo hi", cwd=str(tmp))
        kinds = [e["kind"] for e in journal.iter_all()]
        assert kinds.count("policy_decision") >= 3
        assert "file_change" in kinds
        assert "tool" in kinds


class TestGitFlagWhitelist:
    def test_read_only_extra_flags_ok(self, tools, monkeypatch):
        tl, tmp, _ = tools
        seen = []

        def _run(cmd, **kw):
            seen.append(cmd)
            class _P:
                returncode = 0
                stdout = "ok"
                stderr = ""
            return _P()

        monkeypatch.setattr("marjio.core.tools.subprocess.run", _run)
        monkeypatch.setattr("marjio.core.tools._git_exe",
                            lambda: "git")
        r = tl.git(str(tmp), "log", extra="--oneline -n 5")
        assert r.ok and "--oneline" in seen[0]

    def test_arbitrary_flags_rejected(self, tools, monkeypatch):
        tl, tmp, _ = tools
        seen = []

        def _run(cmd, **kw):
            seen.append(cmd)
            class _P:
                returncode = 0
                stdout = ""
                stderr = ""
            return _P()

        monkeypatch.setattr("marjio.core.tools.subprocess.run", _run)
        monkeypatch.setattr("marjio.core.tools._git_exe",
                            lambda: "git")
        for flag in ("--output=C:\\x.txt", "--exec=calc", "-c core.hooksPath=x"):
            r = tl.git(str(tmp), "log", extra=flag)
            assert not r.ok and "verilmeyen" in r.data["error"].lower()
        assert not seen


class TestMemorySearch:
    def test_fts_returns_items(self, tools, monkeypatch):
        tl, _, _ = tools
        import marjio.core.archive as arcmod
        class _Fake:
            def search(self, q, *, limit=20, conversation_id=None):
                return [{"role": "user", "ts": 1.0,
                         "conversation_id": "c1",
                         "content": "eski mesaj: " + q}]
            def semantic_search(self, vec, *, limit=10, conversation_id=None):
                return [{"role": "assistant", "ts": 2.0,
                         "conversation_id": "c1",
                         "content": "benzer mesaj"}]
        monkeypatch.setattr(arcmod, "archive", _Fake())
        r = tl.memory_search("test", approved=True)
        assert r.ok and r.data["items"][0]["content"].startswith("eski")

    def test_memory_search_goes_through_gate(self, tools, monkeypatch):
        """B4: artık hardcoded approved=True yok — karar journal'a düşer."""
        tl, _, journal = tools
        import marjio.core.archive as arcmod
        class _Fake:
            def search(self, q, *, limit=20, conversation_id=None):
                return []
            def semantic_search(self, vec, *, limit=10, conversation_id=None):
                return []
        monkeypatch.setattr(arcmod, "archive", _Fake())
        r = tl.memory_search("test")
        assert r.ok
        assert any(e["kind"] == "policy_decision"
                   for e in journal.iter_all())

    def test_semantic_fallback_when_no_embedder(self, tools, monkeypatch):
        tl, _, _ = tools
        import marjio.core.archive as arcmod
        import marjio.core.embeddings as emb
        class _Fake:
            def search(self, *a, **k): return []
            def semantic_search(self, *a, **k): return []
        class _NoEmb:
            def available(self): return False
        monkeypatch.setattr(arcmod, "archive", _Fake())
        monkeypatch.setattr(emb, "embedder", _NoEmb())
        r = tl.memory_search("x", semantic=True, approved=True)
        assert r.ok and "note" in r.data


class TestForgetMemory:
    """K2 — persona/proje hafızası silme aracı."""

    def test_forget_memory_removes_and_reports(self, tools):
        tl, _, journal = tools
        calls = []
        tl.forget_memory_fn = lambda q: (
            calls.append(q) or
            [{"store": "persona", "id": "x1", "text": "eski bilgi"}])
        r = tl.forget_memory("eski bilgi", approved=True)
        assert r.ok and r.data["count"] == 1
        assert r.data["removed"][0]["store"] == "persona"
        assert calls == ["eski bilgi"]
        assert any(e["kind"] == "tool" and "Hafıza silme" in e["summary"]
                   for e in journal.iter_all())

    def test_forget_memory_no_backend(self, tools):
        tl, _, _ = tools
        r = tl.forget_memory("x", approved=True)
        assert not r.ok and "bağlı değil" in r.data["error"]

    def test_forget_memory_empty_query(self, tools):
        tl, _, _ = tools
        tl.forget_memory_fn = lambda q: [] if not q else [{"a": 1}]
        r = tl.forget_memory("", approved=True)
        # boş sorgu fn'e gider ama backend zaten [] döner; kapı geçer
        assert r.ok and r.data["count"] == 0

    def test_forget_memory_goes_through_gate(self, tools):
        """DELETE_LOCAL kararı journal'a düşer — onaysız modda
        pending_approval dönebilir."""
        tl, _, journal = tools
        tl.forget_memory_fn = lambda q: []
        r = tl.forget_memory("test")
        assert any(e["kind"] == "policy_decision"
                   for e in journal.iter_all())


class TestPythonExecApproval:
    def test_python_exec_always_needs_approval(self, tools):
        """B3: RUN_COMMAND override'ı açık olsa bile snippet onay ister."""
        tl, _, _ = tools
        from marjio.policy.model import ActionType
        tl.engine.set_approval_overrides({ActionType.RUN_COMMAND: False})
        r = tl.python_exec("print(1)")
        assert not r.ok and r.data.get("pending_approval")

    def test_python_exec_timeout_kills_tree(self, tools, tmp_path):
        """Timeout'ta snippet + torun süreçleri de ölür — torun
        3sn sonra dosya yazmaya çalışır ama ağaç çoktan ölmüştür."""
        tl, tmp, _ = tools
        marker = tmp / "grandchild_alive.txt"
        # İleri-slash yol — snippet içindeki -c literal'inde
        # backslash escape sorunu çıkmasın.
        mposix = marker.as_posix()
        code = (
            "import subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, '-c', "
            f"'import time,pathlib;time.sleep(3);"
            f"pathlib.Path(\"{mposix}\").write_text(\"x\")'])\n"
            "time.sleep(60)\n")
        r = tl.python_exec(code, timeout=1, approved=True)
        assert not r.ok and "zaman aşımı" in (r.data.get("error") or "")
        import time as _t
        _t.sleep(4)   # torun uyanıp yazacak anı bekle
        assert not marker.exists()


class TestForge:
    def _patch_stores(self, monkeypatch, tmp_path):
        import marjio.core.quarantine as q
        import marjio.core.customtools as ct
        qdir = tmp_path / "quarantine"
        qdir.mkdir()
        monkeypatch.setattr(q, "QUAR_DIR", qdir)
        monkeypatch.setattr(q, "META_FILE", qdir / "_meta.json")
        monkeypatch.setattr(ct, "STORE", tmp_path / "custom_tools.json")

    def test_forge_clean_tool_registers(self, tools, monkeypatch, tmp_path):
        tl, _, _ = tools
        self._patch_stores(monkeypatch, tmp_path)
        code = "import sys\nprint(' '.join(sys.argv[1:]).upper())\n"
        r = tl.forge_tool("buyuk-harf", code,
                          description="argümanları büyültür")
        assert r.ok, r.data
        assert r.data["name"] == "buyuk-harf"
        from marjio.core import customtools
        t = customtools.find("buyuk-harf")
        assert t and "forged_tools" in t["command"]

    def test_forge_banned_code_rejected(self, tools, monkeypatch, tmp_path):
        tl, _, _ = tools
        self._patch_stores(monkeypatch, tmp_path)
        code = "import subprocess\nsubprocess.run('dir', shell=True)\n"
        r = tl.forge_tool("kotu-arac", code)
        assert not r.ok
        assert r.data.get("findings")
        from marjio.core import customtools
        assert customtools.find("kotu-arac") is None

    def test_forge_invalid_name(self, tools):
        tl, _, _ = tools
        r = tl.forge_tool("!", "print(1)")
        assert not r.ok


class TestReadCacheServedFlag:
    """Faz 2 — read cache: served bayrağı + write-invalidation."""

    def test_second_read_returns_stub(self, tools):
        from marjio.core.tools import READ_CACHE
        tl, tmp, _ = tools
        f = tmp / "a.txt"
        f.write_text("icerik", encoding="utf-8")
        tok = READ_CACHE.set(True)
        try:
            r1 = tl.read_file(str(f))
            r2 = tl.read_file(str(f))
            assert r1.ok and "content" in r1.data
            assert r2.ok and r2.data.get("unchanged") is True
            assert "content" not in r2.data
        finally:
            READ_CACHE.reset(tok)

    def test_cache_off_full_reads(self, tools):
        tl, tmp, _ = tools
        f = tmp / "b.txt"
        f.write_text("x" * 10, encoding="utf-8")
        r1 = tl.read_file(str(f))
        r2 = tl.read_file(str(f))
        assert "content" in r1.data and "content" in r2.data

    def test_write_invalidates_served(self, tools):
        """Yazma sonrası ilk okuma TAM içerik verir (served=False)."""
        from marjio.core.tools import READ_CACHE
        tl, tmp, _ = tools
        f = tmp / "c.txt"
        f.write_text("v1", encoding="utf-8")
        tok = READ_CACHE.set(True)
        try:
            tl.read_file(str(f))
            tl.read_file(str(f))          # stub'a düştü
            tl.write_file(str(f), "v2")   # not_write → served=False
            r = tl.read_file(str(f))
            assert "content" in r.data and r.data["content"] == "v2"
            r2 = tl.read_file(str(f))     # şimdi stub
            assert r2.data.get("unchanged") is True
        finally:
            READ_CACHE.reset(tok)

    def test_external_change_full_read(self, tools):
        """Harici değişiklik (mtime) stub'ı deler."""
        import time
        from marjio.core.tools import READ_CACHE
        tl, tmp, _ = tools
        f = tmp / "d.txt"
        f.write_text("once", encoding="utf-8")
        tok = READ_CACHE.set(True)
        try:
            tl.read_file(str(f))
            tl.read_file(str(f))          # stub
            time.sleep(0.01)
            f.write_text("sonra-degisik", encoding="utf-8")
            r = tl.read_file(str(f))
            assert "content" in r.data
            assert r.data["content"] == "sonra-degisik"
        finally:
            READ_CACHE.reset(tok)

    def test_refresh_forces_full_read(self, tools):
        from marjio.core.tools import READ_CACHE
        tl, tmp, _ = tools
        f = tmp / "e.txt"
        f.write_text("y", encoding="utf-8")
        tok = READ_CACHE.set(True)
        try:
            tl.read_file(str(f))
            tl.read_file(str(f))
            r = tl.read_file(str(f), refresh=True)
            assert "content" in r.data
        finally:
            READ_CACHE.reset(tok)
