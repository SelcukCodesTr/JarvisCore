"""GPU yük izleyici (auto-pause) testleri."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import jarviscore.core.loadwatch as lw


def test_sample_shape(monkeypatch):
    monkeypatch.setattr(lw, "sample",
                        lambda: {"util": 50, "mem_used": 1000,
                                 "mem_total": 12000})
    st = lw.update()
    assert st["util"] == 50 and st["busy"] is False
    assert lw.is_busy() is False


def test_busy_above_threshold(monkeypatch):
    monkeypatch.setattr(lw, "sample",
                        lambda: {"util": 95, "mem_used": 11000,
                                 "mem_total": 12000})
    st = lw.update(threshold=85)
    assert st["busy"] is True and lw.is_busy() is True


def test_below_threshold_not_busy(monkeypatch):
    monkeypatch.setattr(lw, "sample",
                        lambda: {"util": 84, "mem_used": 1,
                                 "mem_total": 12000})
    lw.update(threshold=85)
    assert lw.is_busy() is False


def test_sample_failure_not_busy(monkeypatch):
    monkeypatch.setattr(lw, "sample", lambda: None)
    st = lw.update()
    assert st["busy"] is False and st["error"]
