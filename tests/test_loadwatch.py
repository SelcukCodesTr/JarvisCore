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


def test_history_records(monkeypatch):
    monkeypatch.setattr(lw, "sample",
                        lambda: {"util": 10, "mem_used": 1,
                                 "mem_total": 12000, "temp_c": 40,
                                 "power_w": 25.0})
    lw.update()
    h = lw.history(10)
    assert h and h[-1]["util"] == 10 and h[-1]["temp_c"] == 40


def test_sample_parses_temp_power(monkeypatch):
    class P:
        def __init__(self, out):
            self.returncode = 0
            self.stdout = out
    def fake_run(args, **k):
        if any("compute-apps" in str(a) for a in args):
            return P("1234, C:\\Games\\game.exe, 2048 MiB\n"
                     "99, llama-server.exe, 9000 MiB\n")
        return P("63, 872, 12288, 55, 30.5\n")
    monkeypatch.setattr(lw.subprocess, "run", fake_run)
    s = lw.sample()
    assert s["util"] == 63 and s["temp_c"] == 55 and s["power_w"] == 30.5
    # llama-server elenir, oyun kalır
    assert len(s["external_gpu"]) == 1
    assert s["external_gpu"][0]["name"].endswith("game.exe")


def test_gpu_compute_apps_empty(monkeypatch):
    class P:
        returncode = 0
        stdout = ""
    monkeypatch.setattr(lw.subprocess, "run", lambda *a, **k: P())
    assert lw._gpu_compute_apps() == []
