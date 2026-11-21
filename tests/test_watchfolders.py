"""Sıcak klasör (watch folder) testleri."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import jarviscore.core.watchfolders as wf


def _reset(monkeypatch, tmp_path):
    monkeypatch.setattr(wf, "STORE", tmp_path / "wf.json")


def test_add_requires_dir(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    r = wf.add(str(tmp_path / "yok"))
    assert r["ok"] is False


def test_baseline_no_events(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    d = tmp_path / "izle"
    d.mkdir()
    (d / "a.txt").write_text("x")
    wf.add(str(d))
    assert wf.scan() == []  # mevcut dosyalar baseline


def test_new_file_detected(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    d = tmp_path / "izle"
    d.mkdir()
    wf.add(str(d))
    time.sleep(0.02)
    (d / "yeni.txt").write_text("içerik")
    ev = wf.scan()
    assert len(ev) == 1 and ev[0]["count"] == 1
    assert ev[0]["files"][0]["path"].endswith("yeni.txt")
    # tekrar tarama → olay yok
    assert wf.scan() == []


def test_modified_file_detected(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    d = tmp_path / "izle"
    d.mkdir()
    f = d / "a.txt"
    f.write_text("v1")
    wf.add(str(d))
    time.sleep(0.02)
    f.write_text("v2-daha-uzun")
    ev = wf.scan()
    assert ev and ev[0]["count"] == 1


def test_remove_and_toggle(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    d = tmp_path / "izle"
    d.mkdir()
    rec = wf.add(str(d))["watch"]
    assert wf.set_enabled(rec["id"], False) is True
    (d / "x.txt").write_text("x")
    assert wf.scan() == []  # kapalı → tarama yok
    assert wf.remove(rec["id"]) is True
    assert wf.list_watches() == []


def test_pattern_filter(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    d = tmp_path / "izle"
    d.mkdir()
    wf.add(str(d), pattern="*.py")
    time.sleep(0.02)
    (d / "a.txt").write_text("x")
    (d / "b.py").write_text("x")
    ev = wf.scan()
    names = [Path(f["path"]).name for f in ev[0]["files"]]
    assert names == ["b.py"]
