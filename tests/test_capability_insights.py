"""Yetenek içgörüleri + custom-tool beklenti regresyon testleri.

Kapsam:
- capabilityinsights.compute: kullanım sayaçları (30g/90g),
  kullanılmayanlar, örtüşme, sağlık skoru, ret deseni, 7g grafik
- customtools.set_expect: test beklentisi regex alanı
"""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import marjio.core.capabilityinsights as ci
import marjio.core.customtools as ct


class FakeJournal:
    def __init__(self, entries):
        self._e = entries

    def tail(self, n, since=None, before=None):
        return self._e


def _entry(kind, summary, data=None, age_days=1):
    return {"ts": time.time() - age_days * 86400,
            "kind": kind, "summary": summary, "data": data or {}}


@pytest.fixture(autouse=True)
def _fresh_cache():
    ci._CACHE.update({"t": 0.0, "data": None})
    yield
    ci._CACHE.update({"t": 0.0, "data": None})


def _tools():
    return [
        {"id": "t1", "name": "disk-temizle", "command": "clean {args}",
         "enabled": True},
        {"id": "t2", "name": "yedek", "command": "backup {args}",
         "enabled": True},
        {"id": "t3", "name": "kapali", "command": "x {args}",
         "enabled": False},
    ]


def _mcp():
    return [
        {"id": "m1", "name": "fs", "enabled": True, "fail_count": 0},
        {"id": "m2", "name": "bozuk", "enabled": True, "fail_count": 4},
        {"id": "m3", "name": "kapali", "enabled": False},
    ]


def _skills():
    return [
        {"id": "s1", "status": "approved", "tools": ["git", "pytest"]},
        {"id": "s2", "status": "candidate", "tools": ["x"]},
    ]


class TestUsage:
    def test_tool_calls_counted_30d(self):
        j = FakeJournal([
            _entry("tool", "Özel araç çağrıldı: disk-temizle",
                   {"tool_id": "t1"}),
            _entry("tool", "MCP çağrısı", {"server": "m1", "tool": "x"}),
            _entry("skills", "Skill çağrıldı: s1", {"skill_id": "s1"}),
            # durum değişimi invoke SAYILMAZ
            _entry("skills", "Skill onaylandı: s1", {"skill_id": "s1"}),
        ])
        out = ci.compute(j, _tools(), _skills(), _mcp())
        assert out["usage"]["custom"]["t1"] == 1
        assert out["usage"]["mcp"]["m1"] == 1
        assert out["usage"]["skills"]["s1"] == 1
        assert out["usage"]["tool_calls_30d"] == 2

    def test_old_call_not_in_30d_but_in_90d(self):
        j = FakeJournal([
            _entry("tool", "eski", {"tool_id": "t1"}, age_days=60),
        ])
        out = ci.compute(j, _tools(), _skills(), _mcp())
        assert out["usage"]["custom"].get("t1", 0) == 0
        # 90g'de çağrıldığı için "kullanılmayan" listesine girmez
        assert "t1" not in out["unused_90d"]["custom"]


class TestUnused:
    def test_never_called_listed(self):
        j = FakeJournal([])
        out = ci.compute(j, _tools(), _skills(), _mcp())
        assert set(out["unused_90d"]["custom"]) == {"t1", "t2"}
        # kapalı araç sayılmaz
        assert "t3" not in out["unused_90d"]["custom"]
        assert set(out["unused_90d"]["mcp"]) == {"m1", "m2"}
        # candidate skill sayılmaz, approved sayılır
        assert out["unused_90d"]["skills"] == ["s1"]


class TestDuplicates:
    def test_same_normalized_command_flagged(self):
        tools = _tools() + [
            {"id": "t4", "name": "temiz2",
             "command": "  CLEAN   {query}  ", "enabled": True}]
        j = FakeJournal([])
        out = ci.compute(j, tools, _skills(), _mcp())
        assert ["disk-temizle", "temiz2"] in out["duplicates"]


class TestHealth:
    def test_fail_count_marks_bad(self):
        j = FakeJournal([])
        out = ci.compute(j, _tools(), _skills(), _mcp())
        h = out["health"]
        assert h["score"] < 100
        bad = [i for i in h["issues"] if i["level"] == "bad"]
        assert bad and bad[0]["id"] == "m2"

    def test_denials_warn(self):
        j = FakeJournal([
            _entry("policy_decision", "custom:disk-temizle",
                   {"tool": "custom_tool",
                    "target": "clean C:\\",
                    "decision": {"allowed": False}}),
        ] * 3)
        out = ci.compute(j, _tools(), _skills(), _mcp())
        assert out["denials"].get("clean C:\\") == 3
        warns = [i for i in out["health"]["issues"]
                 if i["level"] == "warn"]
        assert warns

    def test_daily_buckets(self):
        j = FakeJournal([
            _entry("tool", "x", {"tool_id": "t1"}),
            _entry("tool", "x", {"tool_id": "t1"}),
        ])
        out = ci.compute(j, _tools(), _skills(), _mcp())
        assert sum(out["usage"]["daily_7d"].values()) == 2

    def test_cache_returns_same(self):
        j = FakeJournal([])
        a = ci.compute(j, _tools(), _skills(), _mcp())
        b = ci.compute(j, _tools(), _skills(), _mcp())
        assert a is b


class TestExpect:
    def test_set_expect_roundtrip(self, monkeypatch, tmp_path):
        monkeypatch.setattr(ct, "STORE", tmp_path / "ct.json")
        r = ct.add("arac", "echo {args}")
        tid = r["tool"]["id"]
        assert ct.get(tid)["expect"] == ""
        ct.set_expect(tid, "merhaba.*")
        assert ct.get(tid)["expect"] == "merhaba.*"
        ct.set_expect(tid, "")
        assert ct.get(tid)["expect"] == ""

    def test_add_accepts_expect(self, monkeypatch, tmp_path):
        monkeypatch.setattr(ct, "STORE", tmp_path / "ct.json")
        r = ct.add("arac", "echo {args}", expect="ok")
        assert r["tool"]["expect"] == "ok"
