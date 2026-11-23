"""Faz H (2+3) — eval fixture'ları ve kod benchmark'ı için OFFLINE testler.

Ağ yok, canlı model yok: BFCL fixture'ları CLI'nin kendi yükleyicisiyle
okunur, puanlama yardımcıları fake yanıtla sınanır, kod benchmark'ı yerel
``--dry-run`` çözümleriyle koşar.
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
def eval_mod():
    return _module("_jc_eval_toolcall", ROOT / "tools" / "eval_toolcall.py")


@pytest.fixture(scope="module")
def bench_mod():
    return _module("_jc_bench_coder", ROOT / "tools" / "bench_coder.py")


# --- Faz H / 2: BFCL fixture'ları -----------------------------------------

def test_fixture_paths_prefer_tracked(eval_mod):
    paths = eval_mod._fixture_paths()
    assert len(paths) == 2
    assert all(p.parent == FIXTURES for p in paths), paths
    assert all(p.is_file() for p in paths), paths


def test_bfcl_all_items_load_via_cli_loader(eval_mod):
    items = eval_mod._load_items(10 ** 6)
    assert len(items) >= 100, len(items)
    assert len({it["id"] for it in items}) == len(items)


def test_bfcl_records_have_required_keys(eval_mod):
    for it in eval_mod._load_items(10 ** 6):
        assert {"id", "question", "function", "execution_result_type",
                "ground_truth"} <= set(it), it.get("id")
        assert it["question"] and isinstance(it["question"], list)
        assert it["function"] and isinstance(it["function"], list)
        assert it["ground_truth"] and isinstance(it["ground_truth"], list)
        assert all(isinstance(x, str) and x.strip() for x in it["ground_truth"])
        assert all(isinstance(f, dict) and f.get("name")
                   for f in it["function"])
        assert isinstance(it["execution_result_type"], list)


def test_bfcl_ground_truth_scoring_offline(eval_mod):
    from jarviscore.core.orchestrator import parse_model_tool_calls

    gt = "geometry_area_circle(radius=15)"
    name, args = eval_mod._parse_ground_truth(gt)
    assert (name, args) == ("geometry_area_circle", {"radius": 15})

    fake_response = ('Kullanılacak çağrı:\n'
                     '```tool\n'
                     '{"tool": "geometry_area_circle", "radius": 15}\n'
                     '```\n')
    calls = parse_model_tool_calls(fake_response)
    assert calls, fake_response
    ok, why = eval_mod._score(calls[0], name, args)
    assert ok, why

    bad_ok, bad_why = eval_mod._score(
        {"tool": "wrong_tool", "radius": 15}, name, args)
    assert not bad_ok and "ad:" in bad_why

    assert eval_mod._norm("15.0") == 15.0
    assert eval_mod._norm([1, 2]) == (1.0, 2.0)
    _, tuple_args = eval_mod._parse_ground_truth(
        "get_distance(pointA=(45.76, 4.85), pointB=(48.85, 2.35))")
    assert eval_mod._norm(tuple_args["pointA"]) == (45.76, 4.85)


def test_eval_write_result_schema(eval_mod, tmp_path):
    out = tmp_path / "nested" / "eval.json"
    payload = {
        "model": "fake-model",
        "ts": 1700000000.5,
        "items": 3,
        "ok": 2,
        "fail": 1,
        "err": 0,
        "accuracy": 2 / 3,
        "tool_stats": {"geometry_area_circle": {"ok": 2, "total": 3}},
    }
    eval_mod.write_result(out, payload)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data == payload
    assert set(data) == {"model", "ts", "items", "ok", "fail", "err",
                         "accuracy", "tool_stats"}
    assert set(data["tool_stats"]["geometry_area_circle"]) == {"ok", "total"}


# --- Faz H / 3: coder benchmark -------------------------------------------

def test_coder_fixtures_valid(bench_mod):
    tasks = bench_mod.load_tasks()
    assert len(tasks) >= 12
    assert len({t["id"] for t in tasks}) == len(tasks)
    for t in tasks:
        assert {"id", "prompt", "language", "reference_tests",
                "timeout_seconds"} <= set(t), t.get("id")
        assert t["prompt"].strip() and t["language"] == "python"
        assert "def test_" in t["reference_tests"]
        assert t["timeout_seconds"] > 0

    good = bench_mod.load_known_good()
    assert {t["id"] for t in tasks} <= set(good)
    assert all(v.strip() for v in good.values())


def test_extract_python_blocks(bench_mod):
    assert bench_mod.extract_code("text\n```python\nx = 1\n```\n") == "x = 1"
    assert bench_mod.extract_code(
        "a\n```python\nx=1\n```\n```py\ny=2\n```") == "x=1\n\ny=2"
    assert bench_mod.extract_code("no fenced code") == ""


def test_pass_at_1_known_good_and_bad(bench_mod):
    tasks = bench_mod.load_tasks()[:2]
    good = bench_mod.load_known_good()
    good_results = [bench_mod.run_task(t, good[t["id"]]) for t in tasks]
    assert all(r["passed"] for r in good_results), good_results

    bad_results = [bench_mod.run_task(t, "def broken():\n    return None\n")
                   for t in tasks]
    assert all(not r["passed"] for r in bad_results), bad_results
    assert bench_mod.compute_pass_at_1(good_results + bad_results) == 0.5
    assert bench_mod.compute_pass_at_1([]) == 0.0


def test_run_bench_with_stubbed_chat(bench_mod):
    tasks = bench_mod.load_tasks()[:4]
    good = bench_mod.load_known_good()
    bad_id = tasks[-1]["id"]

    def chat_fn(task):
        code = good[task["id"]]
        if task["id"] == bad_id:
            return "```python\ndef wrong_impl():\n    return 42\n```"
        return f"```python\n{code}\n```"

    result = bench_mod.run_bench(tasks, chat_fn, model="stub-model")
    assert set(result) == {"model", "ts", "results", "summary"}
    assert result["model"] == "stub-model"
    assert set(result["summary"]) == {"total", "passed", "failed", "pass@1"}
    assert result["summary"]["total"] == 4
    assert result["summary"]["passed"] == 3
    assert result["summary"]["failed"] == 1
    assert abs(result["summary"]["pass@1"] - 0.75) < 1e-9
    for r in result["results"]:
        assert {"id", "passed", "reason"} <= set(r)


def test_dry_run_offline_writes_json(bench_mod, tmp_path):
    out = tmp_path / "coder_result.json"
    rc = bench_mod.main(["--dry-run", "--items", "2", "--out", str(out)])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["summary"]["total"] == 2
    assert data["summary"]["passed"] == 2
    assert data["summary"]["pass@1"] == 1.0
