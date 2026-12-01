"""Çevrimdışı eval harness testleri — tools/eval_rules.py + fixture'lar.

BFCL/coder bench canlı model ister; bu süit ise kural-niyeti, politika
motoru ve araç-çağrısı parser'ını deterministik sınar. Regresyon kapısı:
herhangi bir kural/politika/parser değişikliği doğruluğu düşürürse
pytest kırmızı verir.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tools" / "eval" / "fixtures"


def _module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ev():
    return _module("_jc_eval_rules", ROOT / "tools" / "eval_rules.py")


# --- fixture şema ---------------------------------------------------------

def _all_cases():
    out = []
    for suite, fname in (("rules", "rule_intent_cases.json"),
                         ("policy", "policy_cases.json"),
                         ("parse", "parse_cases.json"),
                         ("contract", "contract_cases.json")):
        data = json.loads((FIXTURES / fname).read_text(encoding="utf-8"))
        assert data["version"] == 1
        for c in data["cases"]:
            out.append((suite, c))
    return out


def test_fixtures_valid(ev):
    all_cases = _all_cases()
    assert len(all_cases) >= 60
    seen = set()
    for suite, c in all_cases:
        assert c["id"] not in seen, f"tekrarlanan id: {c['id']}"
        seen.add((suite, c["id"]))
        if suite == "rules":
            assert "msg" in c and c["msg"].strip()
            exp = c.get("expect")
            assert exp is None or isinstance(exp, dict)
            if isinstance(exp, dict):
                assert exp.get("tool"), c["id"]
        elif suite == "policy":
            assert {"mode", "type", "expect"} <= set(c), c["id"]
            assert set(c["expect"]) == {"allowed", "requires_approval"}
        elif suite == "contract":
            assert "must_contain" in c or "must_not_contain" in c, c["id"]
            for s in c.get("must_contain", []) + c.get("must_not_contain", []):
                assert isinstance(s, str) and s, c["id"]
        else:
            assert "text" in c and isinstance(c.get("expect"), list)


def test_rules_suite_covers_both_directions(ev):
    cases = ev.load_cases("rules")
    nulls = [c for c in cases if c.get("expect") is None]
    hits = [c for c in cases if c.get("expect")]
    # hem deterministik araç hem modele-düşme yolu sınanmalı
    assert len(nulls) >= 10 and len(hits) >= 25


# --- skorlama yardımcıları -------------------------------------------------

def test_args_match_subset(ev):
    ok, _ = ev._args_match({"path": "a.txt"},
                           {"path": "a.txt", "content": "x"})
    assert ok
    ok, why = ev._args_match({"path": "b.txt"}, {"path": "a.txt"})
    assert not ok and "arg" in why
    ok, why = ev._args_match({"missing": 1}, {"path": "a.txt"})
    assert not ok and "eksik" in why
    ok, _ = ev._args_match(None, {"path": "a.txt"})
    assert ok


def test_match_expect_null_and_dict(ev):
    ok, _ = ev._match_expect(None, None)
    assert ok
    ok, why = ev._match_expect(None, {"tool": "x"})
    assert not ok
    ok, _ = ev._match_expect({"tool": "read_file", "args": {"path": "a"}},
                             {"tool": "read_file", "path": "a", "x": 1})
    assert ok
    ok, _ = ev._match_expect([{"tool": "a"}, {"tool": "b"}],
                             [{"tool": "a"}, {"tool": "b"}])
    assert ok
    ok, why = ev._match_expect([{"tool": "a"}], [{"tool": "a"}, {"tool": "b"}])
    assert not ok and "sayısı" in why


# --- tam koşu: üç süit de %100 olmalı --------------------------------------

def test_all_suites_pass(ev):
    report = {s: ev.run_suite(s) for s in ev.SUITES}
    for s, r in report.items():
        fails = [c for c in r["cases"] if not c["ok"]]
        assert r["accuracy"] == 1.0, (
            f"{s} süiti geriledi: " +
            "; ".join(f"{c['id']} ({c['why']})" for c in fails))


def test_main_exit_zero_and_report(ev, tmp_path):
    out = tmp_path / "r.json"
    rc = ev.main(["--out", str(out)])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert set(data["suites"]) == set(ev.SUITES)
    assert data["accuracy"] == 1.0
    assert data["cases_total"] == data["cases_passed"] > 0


def test_main_min_accuracy_gate(ev, tmp_path):
    out = tmp_path / "r.json"
    rc = ev.main(["--suite", "rules", "--min-accuracy", "1.1",
                  "--out", str(out)])
    assert rc == 1
