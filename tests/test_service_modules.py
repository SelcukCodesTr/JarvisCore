"""Servis modülleri regresyon testleri: journal, memory, workspace,
planner, notify, quarantine, customtools, tooldiscovery.

customtools/tooldiscovery/quarantine modül düzeyinde sabit DATA
yolları kullanır — testler monkeypatch ile tmp_path'e yönlendirir,
gerçek data/ dosyalarına dokunulmaz.
"""
import json

import pytest

from jarviscore.core import customtools, tooldiscovery
from jarviscore.core.journal import Journal
from jarviscore.core.memory import MemoryStore
from jarviscore.core.planner import looks_like_plan, split_steps
from jarviscore.core.quarantine import Quarantine
from jarviscore.core.workspace import WorkspaceRegistry


@pytest.fixture()
def journal(tmp_path):
    return Journal(tmp_path / "journal.jsonl")


@pytest.fixture()
def mem(tmp_path):
    return MemoryStore(tmp_path / "mem.json")


@pytest.fixture()
def ws(tmp_path):
    return WorkspaceRegistry(tmp_path / "ws.json")


class TestJournal:
    def test_append_tail(self, journal):
        journal.append("chat", "merhaba", data={"x": 1})
        journal.append("file_change", "a.txt yazıldı")
        tail = journal.tail(10)
        assert len(tail) == 2
        assert tail[0]["kind"] == "chat"
        assert tail[0]["data"]["x"] == 1

    def test_tail_limits(self, journal):
        for i in range(20):
            journal.append("system", f"m{i}")
        assert len(journal.tail(5)) == 5

    def test_persistence(self, tmp_path):
        p = tmp_path / "j.jsonl"
        Journal(p).append("chat", "kalıcı")
        j2 = Journal(p)
        assert j2.tail(1)[0]["summary"] == "kalıcı"


class TestMemory:
    def test_remember_recall(self, mem):
        mem.remember("p1", "note", "proje kırmızı tema kullanıyor")
        hits = [e for e in mem.recall("p1") if "tema" in e["content"]]
        assert hits

    def test_recall_wrong_project_empty(self, mem):
        mem.remember("p1", "note", "gizli not")
        assert all("gizli" not in e["content"]
                   for e in mem.recall("p2"))

    def test_forget(self, mem):
        mem.remember("p1", "note", "silinecek")
        eid = [e for e in mem.recall("p1")
               if "silinecek" in e["content"]][0]["id"]
        assert mem.forget(eid)
        assert all("silinecek" not in e["content"]
                   for e in mem.recall("p1"))


class TestWorkspace:
    def test_project_crud(self, ws):
        p = ws.create_project("test", "C:/tmp/x")
        assert ws.get(p["id"])["name"] == "test"
        assert ws.update_project(p["id"], name="yeni")
        assert ws.get(p["id"])["name"] == "yeni"
        assert ws.delete_project(p["id"])
        assert ws.get(p["id"]) is None

    def test_tasks(self, ws):
        p = ws.create_project("t", "C:/tmp")
        t = ws.add_task(p["id"], "ilk görev")
        tasks = ws.list_tasks(p["id"])
        assert len(tasks) == 1
        ws.set_task_status(p["id"], t["id"], "tamamlandi")
        assert ws.list_tasks(p["id"])[0]["status"] == "tamamlandi"

    def test_set_mode(self, ws):
        p = ws.create_project("t", "C:/tmp")
        assert ws.set_mode(p["id"], "serbest")
        assert ws.get(p["id"])["permission_mode"] == "serbest"


class TestPlanner:
    def test_split_steps(self):
        steps = split_steps("önce a.txt oku, sonra b.txt yaz")
        assert len(steps) >= 2

    def test_looks_like_plan_positive(self):
        assert looks_like_plan("önce dosyayı oku sonra klasörü listele")

    def test_looks_like_plan_negative_chat(self):
        assert not looks_like_plan("merhaba nasılsın bugün")


class TestCustomTools:
    @pytest.fixture(autouse=True)
    def _iso(self, tmp_path, monkeypatch):
        monkeypatch.setattr(customtools, "STORE",
                            tmp_path / "custom_tools.json")

    def test_add_find_remove(self):
        res = customtools.add("testcmd", "echo {args}",
                              description="test")
        assert res["ok"] and res["tool"]["id"]
        tid = res["tool"]["id"]
        assert customtools.find("testcmd") is not None
        assert customtools.remove(tid)
        assert customtools.find("testcmd") is None

    def test_render(self):
        assert "hello" in customtools.render("echo {args}", "hello")

    def test_set_enabled(self):
        res = customtools.add("x", "echo hi")
        customtools.set_enabled(res["tool"]["id"], False)
        assert customtools.find("x") is None  # enabled_only
        assert customtools.find("x", enabled_only=False) is not None


class TestQuarantine:
    @pytest.fixture()
    def quar(self, tmp_path, journal):
        qdir = tmp_path / "quar"
        import jarviscore.core.quarantine as qmod
        # QUAR_DIR/META_FILE modül sabiti — instance'a monkeypatch yerine
        # submit'in kullandığı yola tmp yönlendirmek için modül attr'ları
        return Quarantine(journal=journal)

    def test_submit_and_decide(self, tmp_path, journal, monkeypatch):
        import jarviscore.core.quarantine as qmod
        monkeypatch.setattr(qmod, "QUAR_DIR", tmp_path / "quar")
        monkeypatch.setattr(qmod, "META_FILE",
                            tmp_path / "quar" / "_meta.json")
        src = tmp_path / "supheli.txt"
        src.write_text("içerik", encoding="utf-8")
        q = Quarantine(journal=journal)
        res = q.submit(src)
        assert res["ok"]
        rec = res["record"]
        items = q.list()
        assert any(i["id"] == rec["id"] for i in items)
        out = q.decide(rec["id"], approve=False)
        assert out["ok"]
        assert q.get(rec["id"])["verdict"] != "pending"
        # reddedilen dosya karantinadan silinir
        assert not __import__("pathlib").Path(rec["path"]).exists()

    def test_ast_scan_catches_dynamic_code(self, tmp_path, journal,
                                           monkeypatch):
        """B2: regex ile yakalanmayan AST desenleri bulgu üretmeli."""
        import jarviscore.core.quarantine as qmod
        monkeypatch.setattr(qmod, "QUAR_DIR", tmp_path / "quar")
        monkeypatch.setattr(qmod, "META_FILE",
                            tmp_path / "quar" / "_meta.json")
        src = tmp_path / "arac.py"
        src.write_text("kod = compile('print(1)', '<s>', 'exec')\n"
                       "kod\n", encoding="utf-8")
        rec = Quarantine(journal=journal).submit(src)["record"]
        assert rec["verdict"] == "pending"
        assert any("dinamik kod" in f for f in rec["findings"])

    def test_ast_scan_catches_module_import(self, tmp_path, journal,
                                            monkeypatch):
        import jarviscore.core.quarantine as qmod
        monkeypatch.setattr(qmod, "QUAR_DIR", tmp_path / "quar")
        monkeypatch.setattr(qmod, "META_FILE",
                            tmp_path / "quar" / "_meta.json")
        src = tmp_path / "ag.py"
        src.write_text("import socket\ns = socket.socket()\n",
                       encoding="utf-8")
        rec = Quarantine(journal=journal).submit(src)["record"]
        assert rec["verdict"] == "pending"
        assert any("socket" in f for f in rec["findings"])

    def test_binary_and_syntax_error_need_human_approval(
            self, tmp_path, journal, monkeypatch):
        import jarviscore.core.quarantine as qmod
        monkeypatch.setattr(qmod, "QUAR_DIR", tmp_path / "quar")
        monkeypatch.setattr(qmod, "META_FILE",
                            tmp_path / "quar" / "_meta.json")
        q = Quarantine(journal=journal)
        binary = tmp_path / "gorsel.png"
        binary.write_bytes(b"\x89PNG\r\n\x1a\n")
        assert q.submit(binary)["record"]["verdict"] == "pending"

        broken = tmp_path / "bozuk.py"
        broken.write_text("def x(:\n", encoding="utf-8")
        rec = q.submit(broken)["record"]
        assert rec["verdict"] == "pending"
        assert rec["findings"]

    def test_clean_python_still_auto_approved(self, tmp_path, journal,
                                              monkeypatch):
        import jarviscore.core.quarantine as qmod
        monkeypatch.setattr(qmod, "QUAR_DIR", tmp_path / "quar")
        monkeypatch.setattr(qmod, "META_FILE",
                            tmp_path / "quar" / "_meta.json")
        src = tmp_path / "temiz.py"
        src.write_text("import sys\nprint(' '.join(sys.argv[1:]))\n",
                       encoding="utf-8")
        rec = Quarantine(journal=journal).submit(src)["record"]
        assert rec["verdict"] == "approved"

    def test_approve_keeps_file_marks_verdict(self, tmp_path, journal,
                                              monkeypatch):
        import jarviscore.core.quarantine as qmod
        monkeypatch.setattr(qmod, "QUAR_DIR", tmp_path / "quar")
        monkeypatch.setattr(qmod, "META_FILE",
                            tmp_path / "quar" / "_meta.json")
        src = tmp_path / "temiz.txt"
        src.write_text("masum", encoding="utf-8")
        q = Quarantine(journal=journal)
        rec = q.submit(src)["record"]
        out = q.decide(rec["id"], approve=True)
        assert out["ok"]
        got = q.get(rec["id"])
        assert got["verdict"] == "approved"
        # onaylanan dosya silinmez — karantinada kalır, işaretlenir
        assert __import__("pathlib").Path(rec["path"]).exists()


class TestToolDiscovery:
    @pytest.fixture(autouse=True)
    def _iso(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tooldiscovery, "STORE",
                            tmp_path / "tool_candidates.json")

    def test_list_empty(self):
        assert tooldiscovery.list_candidates() == []

    def test_patch_remove_missing(self):
        assert tooldiscovery.patch("yok", enabled=False) is None
        assert tooldiscovery.remove("yok") is False
