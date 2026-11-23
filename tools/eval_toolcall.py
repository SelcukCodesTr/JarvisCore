"""BFCL tool-calling eval — JarvisCore ```tool``` protokolüne uyum ölçer.

Kullanım:
    python tools/eval_toolcall.py --base http://127.0.0.1:8085 --items 30
    python tools/eval_toolcall.py --model qwen3-coder-next --out r.json

BFCL exec_simple/exec_parallel kayıtlarını tek-tur chat completion'a
çevirir, modelin ürettiği ```tool bloğunu ground truth ile karşılaştırır.
Çıktı: doğruluk %, ortalama token, kaçırılan örnekler. --out verilirse
ayrıca routing/BFCL profili için makine okunabilir JSON yazılır.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

# Faz H: sürüm kontrollü fixture'lar öncelikli; eski gitignored konum fallback.
FIXTURE_DIR = ROOT / "tools" / "eval" / "fixtures"
EVAL_DIR = ROOT / "data" / "eval"
TRACKED_FILES = ["bfcl_exec_simple.json", "bfcl_exec_parallel.json"]
FILES = ["BFCL_v3_exec_simple.json", "BFCL_v3_exec_parallel.json"]

_SYS_TMPL = """Sen bir araç kullanan asistansın. Kullanıcının isteği için
gereken araç çağrısını aşağıdaki formatta yap:

```tool
{{"tool": "<araç_adı>", "<parametre>": <değer>, ...}}
```

Kullanılabilir araçlar:
{tools}

Yanıtını YALNIZCA ```tool bloğu ile bitir; blok dışında hiçbir metin
yazma. Birden çok bağımsız çağrı gerekiyorsa her biri için ayrı
```tool bloğu kullan."""


def _schema_line(fn: dict) -> str:
    params = fn.get("parameters", {}).get("properties", {})
    req = set(fn.get("parameters", {}).get("required", []))
    parts = []
    for name, spec in params.items():
        t = spec.get("type", "any")
        desc = spec.get("description", "")
        mark = " (zorunlu)" if name in req else ""
        parts.append(f"    - {name}: {t}{mark} — {desc}")
    return (f"- {fn['name']}: {fn.get('description', '')}\n"
            + "\n".join(parts))


def _fixture_paths() -> list[Path]:
    """Her fixture için izlenen yolu, yoksa eski data/eval yolunu döner."""
    paths = []
    for tracked, legacy in zip(TRACKED_FILES, FILES):
        p = FIXTURE_DIR / tracked
        paths.append(p if p.exists() else EVAL_DIR / legacy)
    return paths


def _read_records(path: Path) -> list[dict]:
    """Hem JSON array (izlenen fixture) hem JSONL (eski dosya) okur."""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if text.startswith("["):
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValueError(f"{path}: beklenen JSON array")
        return data
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _load_items(limit: int) -> list[dict]:
    items: list[dict] = []
    for p in _fixture_paths():
        if p.exists():
            items.extend(_read_records(p))
    return items[:limit]


def write_result(path, payload: dict) -> Path:
    """Makine tarafından okunabilir sonucu belirtilen yaza (src/data dışı)."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    return out


def _parse_ground_truth(gt: str) -> tuple[str, dict]:
    """'name(k=v, ...)' -> (name, {k: v})"""
    m = re.match(r"\s*(\w+)\s*\((.*)\)\s*$", gt, re.DOTALL)
    if not m:
        return gt.strip(), {}
    name, argstr = m.group(1), m.group(2)
    args = {}
    if argstr.strip():
        try:
            tree = ast.parse(f"f({argstr})", mode="eval")
            call = tree.body
            for kw in call.keywords:
                try:
                    args[kw.arg] = ast.literal_eval(kw.value)
                except Exception:
                    args[kw.arg] = kw.value
        except Exception:
            for part in argstr.split(","):
                if "=" in part:
                    k, v = part.split("=", 1)
                    args[k.strip()] = v.strip().strip("'\"")
    return name, args


def _norm(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip().strip("'\"")
        try:
            return float(s)
        except ValueError:
            return s.lower()
    if isinstance(v, (list, tuple)):
        return tuple(_norm(x) for x in v)
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items()}
    return v


def _score(pred: dict | None, gt_name: str, gt_args: dict) -> tuple[bool, str]:
    if pred is None:
        return False, "tool blogu yok"
    name = pred.get("tool") or pred.get("name") or ""
    if name != gt_name:
        return False, f"ad: {name!r} != {gt_name!r}"
    pargs = {k: v for k, v in pred.items() if k not in ("tool", "name")}
    keys = set(gt_args) | set(pargs)
    bad = []
    for k in keys:
        g, p = gt_args.get(k), pargs.get(k)
        if g is None or p is None:
            bad.append(f"{k}: gt={g!r} pred={p!r}")
        elif _norm(g) != _norm(p):
            bad.append(f"{k}: gt={g!r} pred={p!r}")
    return (not bad), "; ".join(bad) if bad else "ok"


def _chat(base: str, messages: list[dict], max_tokens: int) -> dict:
    body = json.dumps({"messages": messages, "temperature": 0.0,
                       "max_tokens": max_tokens, "stream": False}).encode()
    req = urllib.request.Request(
        f"{base}/v1/chat/completions", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        d = json.loads(r.read().decode())
    ch = d["choices"][0]
    return {"text": ch["message"].get("content") or "",
            "finish": ch.get("finish_reason"),
            "usage": d.get("usage", {})}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8085")
    ap.add_argument("--items", type=int, default=30)
    ap.add_argument("--max-tokens", type=int, default=512)
    ap.add_argument("--model", default="unknown",
                    help="sonuç JSON'una yazılacak model etiketi")
    ap.add_argument("--out", default=None,
                    help="makine okunabilir sonuç JSON yolu (opsiyonel)")
    args = ap.parse_args()

    sys.path.insert(0, str(ROOT / "src"))
    from jarviscore.core.orchestrator import parse_model_tool_calls

    items = _load_items(args.items)
    if not items:
        print("BFCL dosyaları yok — data/eval/ altına indirilmeli")
        return 1

    ok = fail = err = 0
    misses = []
    tool_stats: dict[str, dict[str, int]] = {}
    t_all = time.time()
    for i, it in enumerate(items):
        fns = it.get("function", [])
        tools_desc = "\n".join(_schema_line(f) for f in fns)
        msgs = it["question"][0]  # ilk tur mesajları
        # system prompt'u başa ekle (user/assistant rollerini koru)
        full = [{"role": "system", "content":
                 _SYS_TMPL.format(tools=tools_desc)}] + msgs
        gt_raw = it["ground_truth"][0]
        gt_name, gt_args = _parse_ground_truth(gt_raw)
        stat = tool_stats.setdefault(gt_name, {"ok": 0, "total": 0})
        stat["total"] += 1  # err dahil tüm denenmeler
        try:
            r = _chat(args.base, full, args.max_tokens)
        except Exception as e:
            err += 1
            misses.append((i, it.get("id"), f"HTTP hata: {e}"))
            continue
        text = r["text"]
        calls = parse_model_tool_calls(text)
        pred = calls[0] if calls else None
        good, why = _score(pred, gt_name, gt_args)
        if good:
            ok += 1
            stat["ok"] += 1
        else:
            fail += 1
            misses.append((i, it.get("id"),
                           f"{why} | gt={gt_raw} | cikti={text[:120]!r}"))
        if (i + 1) % 10 == 0:
            print(f"...{i + 1}/{len(items)} "
                  f"(ok={ok} fail={fail} err={err})", flush=True)

    total = ok + fail + err
    print(f"\n=== SONUC ===")
    print(f"toplam={total} ok={ok} fail={fail} err={err} "
          f"dogruluk={ok / max(total - err, 1) * 100:.0f}% "
          f"sure={time.time() - t_all:.0f}s")
    for i, mid, why in misses[:15]:
        print(f"  [{i}] {mid}: {why}")
    if args.out:
        write_result(args.out, {
            "model": args.model,
            "ts": time.time(),
            "items": total,
            "ok": ok,
            "fail": fail,
            "err": err,
            "accuracy": ok / max(total - err, 1),
            "tool_stats": tool_stats,
        })
    return 0


if __name__ == "__main__":
    sys.exit(main())
