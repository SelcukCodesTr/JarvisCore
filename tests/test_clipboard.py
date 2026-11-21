"""Akıllı pano dinleyicisi testleri."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import jarviscore.core.clipboard as cb


def _fake_root(monkeypatch):
    class R:
        def __init__(self):
            self.text = ""
        def withdraw(self): pass
        def clipboard_clear(self): pass
        def clipboard_append(self, t): self.text = t
        def clipboard_get(self):
            if not self.text:
                raise Exception("no selection")
            return self.text
    r = R()
    monkeypatch.setattr(cb, "_tk_root", r)
    return r


def test_new_text_recorded(monkeypatch, tmp_path):
    monkeypatch.setattr(cb, "DATA_PATH", tmp_path / "clip.json")
    cb._state["items"] = []
    cb._state["last_hash"] = None
    r = _fake_root(monkeypatch)
    r.text = "merhaba dünya"
    assert cb._poll_once() == "merhaba dünya"
    assert cb.history(5)[0]["text"] == "merhaba dünya"


def test_duplicate_ignored(monkeypatch, tmp_path):
    monkeypatch.setattr(cb, "DATA_PATH", tmp_path / "clip.json")
    cb._state["items"] = []
    cb._state["last_hash"] = None
    r = _fake_root(monkeypatch)
    r.text = "aynı metin"
    cb._poll_once()
    assert cb._poll_once() is None
    assert len(cb.history(10)) == 1


def test_empty_and_long_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(cb, "DATA_PATH", tmp_path / "clip.json")
    cb._state["items"] = []
    cb._state["last_hash"] = None
    r = _fake_root(monkeypatch)
    r.text = ""
    # boş string strip sonrası elenir
    r.text = "   "
    assert cb._poll_once() is None
    r.text = "x" * 5000
    assert cb._poll_once() is None


def test_clear(monkeypatch, tmp_path):
    monkeypatch.setattr(cb, "DATA_PATH", tmp_path / "clip.json")
    cb._state["items"] = [{"ts": 1, "text": "a", "len": 1}]
    cb._state["last_hash"] = "x"
    assert cb.clear() == 1
    assert cb.history() == []
