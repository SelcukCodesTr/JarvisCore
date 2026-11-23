"""agentruns — kesinti sonrasi otomatik devam kayit katmani testleri."""
import json
import os
import time

import pytest

from jarviscore.core.agentruns import AgentRuns, MAX_RESUME_COUNT


@pytest.fixture()
def runs(tmp_path):
    return AgentRuns(tmp_path / "agentruns.json")


def test_begin_finish_done(runs):
    r = runs.begin("merhaba", project_id="p1")
    assert r["status"] == "running"
    assert r["message"] == "merhaba"
    out = runs.finish(r["id"], ok=True)
    assert out["status"] == "done"
    assert out["ended_at"] is not None
    assert runs.list(status="running") == []


def test_recover_marks_interrupted(runs):
    a = runs.begin("uzun is")
    b = runs.begin("baska is")
    runs.finish(b["id"])
    got = runs.recover()
    assert [r["id"] for r in got] == [a["id"]]
    assert runs.get(a["id"])["status"] == "interrupted"
    # ikinci recover bos doner (idempotent)
    assert runs.recover() == []


def test_resume_of_counts_and_links(runs):
    a = runs.begin("orijinal istek")
    runs.recover()
    b = runs.begin("orijinal istek", resume_of=a["id"])
    assert b["resume_count"] == 1
    assert runs.get(a["id"])["status"] == "resumed"
    # ikinci kesinti + resume
    runs.recover()
    c = runs.begin("orijinal istek", resume_of=b["id"])
    assert c["resume_count"] == 2
    assert runs.get(b["id"])["status"] == "resumed"


def test_resume_count_persisted_across_instances(tmp_path):
    p = tmp_path / "agentruns.json"
    r1 = AgentRuns(p)
    a = r1.begin("is")
    r1.recover()
    b = r1.begin("is", resume_of=a["id"])
    r1.recover()
    # yeni instance ayni dosyayi gorur
    r2 = AgentRuns(p)
    inter = r2.list(status="interrupted")
    assert len(inter) == 1
    assert inter[0]["id"] == b["id"]
    assert inter[0]["resume_count"] == 1


def test_finish_failed_records_error(runs):
    r = runs.begin("x")
    out = runs.finish(r["id"], ok=False, error="model coktu")
    assert out["status"] == "failed"
    assert out["error"] == "model coktu"


def test_prune_keeps_recent(runs):
    for i in range(5):
        r = runs.begin(f"is {i}")
        runs.finish(r["id"])
        time.sleep(0.01)
    dropped = runs.prune(keep=3)
    assert dropped == 2
    assert len(runs.list(limit=100)) == 3


def test_message_truncated(runs):
    r = runs.begin("x" * 1000)
    assert len(r["message"]) == 500


def test_corrupt_file_recovers(tmp_path):
    p = tmp_path / "agentruns.json"
    p.write_text("{bozuk json", encoding="utf-8")
    r = AgentRuns(p)
    assert r.list() == []
    run = r.begin("taze")
    assert run["status"] == "running"


def test_progress_records_tool_steps(runs):
    r = runs.begin("cok adimli is")
    runs.progress(r["id"], tool="write_file",
                  out="dosya yazildi", round_no=1)
    runs.progress(r["id"], tool="run_command",
                  out="pytest 5 yesil", round_no=2)
    got = runs.get(r["id"])
    assert len(got["progress"]) == 2
    assert got["progress"][0]["tool"] == "write_file"
    assert got["progress"][1]["round"] == 2


def test_progress_capped_at_15(runs):
    r = runs.begin("is")
    for i in range(20):
        runs.progress(r["id"], tool=f"t{i}", out="x")
    got = runs.get(r["id"])
    assert len(got["progress"]) == 15
    assert got["progress"][-1]["tool"] == "t19"


def test_progress_unknown_run_noop(runs):
    runs.progress("yokboyle", tool="x")  # hata firlatmamali
