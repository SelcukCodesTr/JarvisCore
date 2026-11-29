"""Skill-from-success testleri."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import marjio.core.skills as skills


def _reset(monkeypatch, tmp_path):
    store = tmp_path / "skill_candidates.json"
    monkeypatch.setattr(skills, "STORE", store)
    return store


def test_observe_requires_tools(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    assert skills.observe("merhaba", []) is None
    assert skills.observe("merhaba", None) is None


def test_single_hit_stays_watching(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    assert skills.observe("csv temizle", ["python_exec"]) is None
    recs = skills.list_skills()
    assert len(recs) == 1 and recs[0]["status"] == "watching"
    assert recs[0]["hits"] == 1


def test_second_hit_becomes_candidate(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    skills.observe("csv temizle", ["python_exec"])
    cand = skills.observe("başka csv", ["python_exec"])
    assert cand is not None and cand["status"] == "candidate"
    assert cand["hits"] == 2


def test_different_tool_sequence_is_new_record(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    skills.observe("a", ["read_file"])
    skills.observe("b", ["write_file"])
    skills.observe("c", ["read_file", "write_file"])
    assert len(skills.list_skills()) == 3


def test_invoke_requires_approved(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    skills.observe("x", ["git"])
    skills.observe("y", ["git"])
    rec = skills.list_skills(status="candidate")[0]
    assert skills.invoke(rec["id"]) is None
    skills.set_status(rec["id"], "approved")
    inv = skills.invoke(rec["id"])
    # example_message ilk gözlemde sabitlenir — "x", "y" değil
    assert inv["message"] == "x"
    assert "git" in inv["hint"]


def test_reject_hides_from_invoke(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    skills.observe("x", ["git"])
    skills.observe("y", ["git"])
    rec = skills.list_skills(status="candidate")[0]
    skills.set_status(rec["id"], "rejected")
    assert skills.invoke(rec["id"]) is None
    assert skills.list_skills(status="candidate") == []


def test_persistence_across_loads(monkeypatch, tmp_path):
    store = _reset(monkeypatch, tmp_path)
    skills.observe("x", ["git"])
    skills.observe("y", ["git"])
    # Yeniden yükleme simülasyonu: _load dosyadan okur
    recs = skills.list_skills()
    assert len(recs) == 1 and recs[0]["hits"] == 2
    assert store.exists()
