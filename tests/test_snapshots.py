"""Durum snapshot deposu testleri."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import jarviscore.core.snapshots as sn


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(sn, "DATA_PATH", tmp_path / "snaps.json")
    sn._store = None
    yield
    sn._store = None


def test_create_and_list():
    r = sn.create("test", {"settings": {"a": 1}, "active_model": "m1"})
    assert r["ok"]
    snaps = sn.list_snaps()
    assert len(snaps) == 1 and snaps[0]["name"] == "test"
    assert "settings" in snaps[0]["keys"]


def test_get_and_remove():
    r = sn.create("x", {"k": 1})
    sid = r["snapshot"]["id"]
    assert sn.get(sid)["data"] == {"k": 1}
    assert sn.get("yok") is None
    assert sn.remove(sid) is True
    assert sn.remove(sid) is False


def test_max_snaps(monkeypatch):
    monkeypatch.setattr(sn, "MAX_SNAPS", 3)
    for i in range(5):
        sn.create(f"s{i}", {})
    assert len(sn.list_snaps()) == 3
