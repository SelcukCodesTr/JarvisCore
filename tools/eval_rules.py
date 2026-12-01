"""Çevrimdışı deterministik eval — kural niyeti + politika + parser.

Canlı model GEREKTİRMEZ: `rule_intent`, `PolicyEngine.evaluate` ve
`parse_model_tool_calls` saf fonksiyonlardır. Amaç regresyon kapısı —
kural sırası/regex değişikliği, politika modu veya parser onarımı
geri adım attığında `pytest` ve bu script yakalar.

Kullanım:
    python tools/eval_rules.py                 # üç süit birden
    python tools/eval_rules.py --suite rules   # tek süit
    python tools/eval_rules.py --out rapor.json

Çıkış kodu: herhangi bir süit --min-accuracy altında kalırsa 1.
Sonuç ayrıca data/eval/rules-<ts>.json altına yazılır.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

FIXTURES = ROOT / "tools" / "eval" / "fixtures"
OUT_DIR = ROOT / "data" / "eval"

SUITES = ("rules", "policy", "parse", "contract")


def load_cases(suite: str) -> list[dict]:
    name = {"rules": "rule_intent_cases.json",
            "policy": "policy_cases.json",
            "parse": "parse_cases.json",
            "contract": "contract_cases.json"}[suite]
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data["cases"]


def _args_match(expected: dict | None, actual: dict) -> tuple[bool, str]:
    """expected args'ın her anahtarı actual'da eşit olmalı (alt küme)."""
    if not expected:
        return True, ""
    for k, v in expected.items():
        if k not in actual:
            return False, f"eksik arg: {k}"
        if actual[k] != v:
            return False, f"arg {k}: beklenen {v!r} != {actual[k]!r}"
    return True, ""


def _match_expect(expect, actual) -> tuple[bool, str]:
    """rules/parse ortak: expect None => actual None/[]; dict => tool+args."""
    if expect is None:
        if actual is None or actual == []:
            return True, ""
        return False, f"None bekleniyordu, gelen: {str(actual)[:120]}"
    if isinstance(expect, dict):
        if not actual:
            return False, "çağrı yok"
        a = actual[0] if isinstance(actual, list) else actual
        if a.get("tool") != expect.get("tool"):
            return False, (f"tool: beklenen {expect.get('tool')!r} "
                           f"!= {a.get('tool')!r}")
        ok, why = _args_match(expect.get("args"), a)
        return ok, why
    # liste beklentisi (parse çoklu çağrı)
    if not isinstance(actual, list):
        return False, f"liste bekleniyordu, gelen: {type(actual)}"
    if len(actual) != len(expect):
        return False, f"çağrı sayısı: {len(actual)} != {len(expect)}"
    for i, (exp, act) in enumerate(zip(expect, actual)):
        if not isinstance(act, dict) or act.get("tool") != exp.get("tool"):
            return False, f"çağrı {i}: tool {act.get('tool') if isinstance(act, dict) else act!r}"
        ok, why = _args_match(exp.get("args"), act)
        if not ok:
            return False, f"çağrı {i}: {why}"
    return True, ""


def run_rules(cases: list[dict]) -> list[dict]:
    from marjio.core.orc_rules import rule_intent
    out = []
    for c in cases:
        try:
            actual = rule_intent(c["msg"])
            ok, why = _match_expect(c.get("expect"), actual)
        except Exception as e:  # kural çökmesi de regresyondur
            ok, why, actual = False, f"istisna: {e}", None
        out.append({"id": c["id"], "ok": ok, "why": why,
                    "msg": c["msg"]})
    return out


def run_policy(cases: list[dict]) -> list[dict]:
    from marjio.policy.engine import PolicyEngine
    from marjio.policy.model import Action, ActionType, PermissionMode
    engines = {}
    out = []
    for c in cases:
        try:
            mode = PermissionMode(c["mode"])
            if mode not in engines:
                engines[mode] = PolicyEngine(mode)
            act = Action(
                type=ActionType(c["type"]),
                path=c.get("path"), url=c.get("url"),
                command=c.get("command"), detail=c.get("detail", ""),
                approved=bool(c.get("approved")))
            d = engines[mode].evaluate(act)
            exp = c["expect"]
            ok = (d.allowed == exp["allowed"]
                  and d.requires_approval == exp["requires_approval"])
            why = "" if ok else (
                f"allowed={d.allowed} appr={d.requires_approval} "
                f"rule={d.matched_rule}")
        except Exception as e:
            ok, why = False, f"istisna: {e}"
        out.append({"id": c["id"], "ok": ok, "why": why})
    return out


def run_parse(cases: list[dict]) -> list[dict]:
    from marjio.core.orc_parse import parse_model_tool_calls
    out = []
    for c in cases:
        try:
            actual = parse_model_tool_calls(c["text"])
            ok, why = _match_expect(c.get("expect"), actual)
        except Exception as e:
            ok, why = False, f"istisna: {e}"
        out.append({"id": c["id"], "ok": ok, "why": why})
    return out


def run_contract(cases: list[dict]) -> list[dict]:
    """TOOL_CONTRACT davranış disiplini — prompt metninde zorunlu
    ilkelerin varlığı / yasak kalıpların yokluğu (regresyon kapısı:
    prompt düzenlemesi bir ilkelyi sessizce düşürürse kırılır)."""
    from marjio.core.prompts import TOOL_CONTRACT
    out = []
    for c in cases:
        missing = [s for s in c.get("must_contain", [])
                   if s not in TOOL_CONTRACT]
        banned = [s for s in c.get("must_not_contain", [])
                  if s in TOOL_CONTRACT]
        ok = not missing and not banned
        why = ""
        if missing:
            why += "eksik ilke: " + ", ".join(missing)
        if banned:
            why += (" | " if why else "") \
                + "yasak kalıp: " + ", ".join(banned)
        out.append({"id": c["id"], "ok": ok, "why": why})
    return out


_RUNNERS = {"rules": run_rules, "policy": run_policy,
            "parse": run_parse, "contract": run_contract}


def run_suite(suite: str) -> dict:
    cases = load_cases(suite)
    results = _RUNNERS[suite](cases)
    ok = sum(1 for r in results if r["ok"])
    return {"suite": suite, "total": len(results), "passed": ok,
            "failed": len(results) - ok,
            "accuracy": ok / len(results) if results else 0.0,
            "cases": results}


def write_result(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--suite", choices=SUITES, default=None,
                    help="tek süit (varsayılan: hepsi)")
    ap.add_argument("--out", type=Path, default=None,
                    help="sonuç JSON yolu (varsayılan: data/eval/rules-<ts>.json)")
    ap.add_argument("--min-accuracy", type=float, default=1.0,
                    help="altına düşerse çıkış kodu 1 (varsayılan: 1.0)")
    args = ap.parse_args(argv)

    suites = [args.suite] if args.suite else list(SUITES)
    report = {"ts": time.time(), "suites": {}, "cases_total": 0,
              "cases_passed": 0}
    worst = 1.0
    for s in suites:
        r = run_suite(s)
        report["suites"][s] = r
        report["cases_total"] += r["total"]
        report["cases_passed"] += r["passed"]
        worst = min(worst, r["accuracy"])
        mark = "OK " if r["accuracy"] >= args.min_accuracy else "FAIL"
        print(f"[{mark}] {s:7s} {r['passed']}/{r['total']} "
              f"({r['accuracy']:.0%})")
        for c in r["cases"]:
            if not c["ok"]:
                print(f"      ✗ {c['id']}: {c['why']}")
    report["accuracy"] = (report["cases_passed"] / report["cases_total"]
                          if report["cases_total"] else 0.0)
    print(f"TOPLAM {report['cases_passed']}/{report['cases_total']} "
          f"({report['accuracy']:.0%})")

    out = args.out or (OUT_DIR /
                       f"rules-{time.strftime('%Y%m%d-%H%M%S')}.json")
    write_result(out, report)
    print(f"rapor: {out}")
    return 0 if worst >= args.min_accuracy else 1


if __name__ == "__main__":
    raise SystemExit(main())
