"""Checkpoint snapshot/restore testleri — v2.4.0 Faz 2."""

import json
from pathlib import Path

import pytest

from marjio.core import checkpoints as ck


@pytest.fixture()
def ck_root(tmp_path, monkeypatch):
    """checkpoints kökünü tmp_path'e yönlendir."""
    monkeypatch.setattr(ck, "CKPT_ROOT", tmp_path / "ckpt")
    return tmp_path


def test_snapshot_and_restore_file(ck_root):
    proj = ck_root / "proj"
    proj.mkdir()
    f = proj / "a.py"
    f.write_text("orijinal", encoding="utf-8")

    e = ck.snapshot("run1", str(f), "write_file", str(proj))
    assert e and e["path"] == str(f)
    assert e["backup"]

    f.write_text("değişti", encoding="utf-8")
    out = ck.restore("run1")
    assert f.read_text(encoding="utf-8") == "orijinal"
    assert out["restored"] == [str(f)]


def test_snapshot_new_file_deleted_on_restore(ck_root):
    proj = ck_root / "proj"
    proj.mkdir()
    f = proj / "yeni.py"

    e = ck.snapshot("run2", str(f), "create_file", str(proj))
    assert e["is_new"]
    f.write_text("yeni içerik", encoding="utf-8")

    out = ck.restore("run2")
    assert not f.exists()
    assert str(f) in out["deleted"]


def test_snapshot_idempotent_same_path(ck_root):
    proj = ck_root / "proj"
    proj.mkdir()
    f = proj / "a.py"
    f.write_text("v1", encoding="utf-8")

    ck.snapshot("run3", str(f), "write_file", str(proj))
    f.write_text("v2", encoding="utf-8")
    ck.snapshot("run3", str(f), "edit_file", str(proj))

    man = ck.list_run("run3")
    assert len(man["files"]) == 1          # ikinci snapshot atlandı
    f.write_text("v3", encoding="utf-8")
    ck.restore("run3")
    assert f.read_text(encoding="utf-8") == "v1"  # run-öncesi hal


def test_relative_path_resolved_with_fs_root(ck_root):
    proj = ck_root / "proj"
    proj.mkdir()
    (proj / "src").mkdir()
    f = proj / "src" / "b.py"
    f.write_text("x", encoding="utf-8")

    e = ck.snapshot("run4", "src/b.py", "write_file", str(proj))
    assert e["path"] == str(f)


def test_manifest_lists_files_and_shell(ck_root):
    proj = ck_root / "proj"
    proj.mkdir()
    (proj / "a.py").write_text("1", encoding="utf-8")
    ck.snapshot("run5", str(proj / "a.py"), "write_file", str(proj))
    man = ck.list_run("run5")
    assert man["exists"]
    assert man["files"][0]["tool"] == "write_file"


def test_restore_index_single(ck_root):
    proj = ck_root / "proj"
    proj.mkdir()
    f1, f2 = proj / "1.py", proj / "2.py"
    f1.write_text("a", encoding="utf-8")
    f2.write_text("b", encoding="utf-8")
    ck.snapshot("run6", str(f1), "write_file", str(proj))
    ck.snapshot("run6", str(f2), "write_file", str(proj))
    f1.write_text("a2", encoding="utf-8")
    f2.write_text("b2", encoding="utf-8")

    out = ck.restore("run6", index=0)
    assert f1.read_text(encoding="utf-8") == "a"
    assert f2.read_text(encoding="utf-8") == "b2"   # dokunulmadı


def test_restore_missing_run(ck_root):
    out = ck.restore("yok-boyle-run")
    assert out["restored"] == [] and out["deleted"] == []


def test_shell_dirty_no_git_repo(ck_root):
    # git reposu olmayan kök → shell_pre/post sessizce geçer
    proj = ck_root / "plain"
    proj.mkdir()
    ck.shell_pre("run7", "ls", str(proj))
    ck.shell_post("run7", str(proj))
    man = ck.list_run("run7")
    assert man.get("shell", []) == []
