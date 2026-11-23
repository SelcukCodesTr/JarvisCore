"""Coder-Next kod görevi benchmark'ı — Faz H / madde 3.

Gerçek kod görevlerini chat-completions uç noktasına gönderir, `````python``
bloklarını çıkarır, geçici bir dizinde referans pytest testleriyle çalıştırır
ve pass@1 (geçen görev oranı) üretir.

Kullanım:
    python tools/bench_coder.py --base http://127.0.0.1:8085 \
        --model qwen3-coder-next --out results/coder.json

    python tools/bench_coder.py --dry-run --items 3   # ağ yok, bilinen çözüm

Güvenlik: kabuk kullanılmaz (subprocess arg listesi), tüm çalıştırmalarda
zaman aşımı vardır, geçici dizinler otomatik silinir, kod boyutu sınırlıdır.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "tools" / "eval" / "fixtures"
TASKS_FILE = FIXTURE_DIR / "coder_tasks.json"
KNOWN_GOOD_FILE = FIXTURE_DIR / "coder_known_good.json"

DEFAULT_BASE = "http://127.0.0.1:8085"
DEFAULT_MODEL = "qwen3-coder-next"
MAX_CODE_CHARS = 100_000
HTTP_TIMEOUT = 600

_CODE_RE = re.compile(r"```(?:python|py)\s*\n?(.*?)```", re.DOTALL | re.IGNORECASE)


def load_tasks(path=TASKS_FILE) -> list[dict]:
    """İzlenen görev fixture'ini yükler."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path}: beklenen JSON array")
    return data


def load_known_good(path=KNOWN_GOOD_FILE) -> dict[str, str]:
    """Görev id -> bilinen-doğru ham Python kaynak kodu eşlemesi."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: beklenen JSON object")
    return data


def extract_code(text: str) -> str:
    """Model yanıtındaki python fenced bloklarını birleştirir."""
    if not text:
        return ""
    blocks = [b.strip() for b in _CODE_RE.findall(text) if b.strip()]
    return "\n\n".join(blocks)[:MAX_CODE_CHARS]


def chat_completion(base: str, model: str, prompt: str, max_tokens: int) -> str:
    """Tek tur chat-completions çağrısı; yanıt metnini döner."""
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + "/v1/chat/completions", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    choice = data["choices"][0]
    return choice.get("message", {}).get("content") or ""


def run_task(task: dict, code: str, timeout: float | None = None) -> dict:
    """Tek görevi geçici dizinde pytest ile çalıştırır.

    ``code`` ham Python kaynak kodudur (fenced blok değil).
    Dönen sözlük: {id, passed, reason}.
    """
    tid = str(task.get("id", "?"))
    tests = task.get("reference_tests", "")
    if not isinstance(tests, str) or "def test_" not in tests:
        return {"id": tid, "passed": False, "reason": "geçersiz referans testi"}
    if not code or not code.strip():
        return {"id": tid, "passed": False, "reason": "python kodu yok"}

    limit = max(1.0, float(timeout if timeout is not None
                           else task.get("timeout_seconds", 30)))
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="jc_coder_") as tmp:
        d = Path(tmp)
        (d / "solution.py").write_text(code[:MAX_CODE_CHARS], encoding="utf-8")
        (d / "test_solution.py").write_text(tests, encoding="utf-8")
        cmd = [sys.executable, "-m", "pytest", "-q", "--no-header",
               "-p", "no:cacheprovider", "test_solution.py"]
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("PYTEST_ADDOPTS", None)
        try:
            proc = subprocess.run(
                cmd, cwd=str(d), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=limit, check=False)
        except subprocess.TimeoutExpired:
            reason = f"timeout ({limit:g}s)"
            return {"id": tid, "passed": False, "reason": reason}
        except OSError as exc:
            return {"id": tid, "passed": False, "reason": f"pytest hatası: {exc}"}

    passed = proc.returncode == 0
    if passed:
        reason = "ok"
    else:
        tail = (proc.stdout or proc.stderr or "").strip()[-600:]
        reason = tail or f"pytest rc={proc.returncode}"
    return {"id": tid, "passed": passed, "reason": reason,
            "seconds": round(time.time() - started, 3)}


def compute_pass_at_1(results: list[dict]) -> float:
    """Geçen görevlerin oranı (0..1)."""
    if not results:
        return 0.0
    return sum(1 for r in results if r.get("passed")) / len(results)


def build_result(model: str, results: list[dict]) -> dict:
    """Makine okunabilir sonuç şeması."""
    passed = sum(1 for r in results if r.get("passed"))
    return {
        "model": model,
        "ts": time.time(),
        "results": results,
        "summary": {
            "total": len(results),
            "passed": passed,
            "failed": len(results) - passed,
            "pass@1": compute_pass_at_1(results),
        },
    }


def write_result(path, payload: dict) -> Path:
    """JSON sonucu --out ile verilen yola yazar (data/src dışı kullanım)."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    return out


def run_bench(tasks: list[dict], chat_fn, model: str = DEFAULT_MODEL,
              limit: int = 0, timeout: float | None = None) -> dict:
    """chat_fn(task) -> ham model yanıtı; fixture tabanlı offline koşumu da destekler."""
    chosen = list(tasks[:limit]) if limit and limit > 0 else list(tasks)
    results = []
    for task in chosen:
        try:
            text = chat_fn(task)
            code = extract_code(text)
        except Exception as exc:
            code = ""
            err = f"chat hatası: {exc}"
        else:
            err = None
        res = run_task(task, code, timeout=timeout)
        if err and not res.get("passed"):
            res["reason"] = err
        results.append(res)
    return build_result(model, results)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--items", type=int, default=0,
                    help="çalıştırılacak görev sayısı (0 = tümü)")
    ap.add_argument("--max-tokens", type=int, default=2048)
    ap.add_argument("--timeout", type=float, default=None,
                    help="görev başına pytest zaman aşımı (saniye)")
    ap.add_argument("--out", default=None, help="sonuç JSON yolu")
    ap.add_argument("--dry-run", action="store_true",
                    help="ağ yerine coder_known_good.json çözümlerini kullan")
    args = ap.parse_args(argv)

    tasks = load_tasks()
    if not tasks:
        print("coder_tasks.json boş")
        return 1

    if args.dry_run:
        good = load_known_good()
        missing = [t["id"] for t in tasks if t.get("id") not in good]
        if missing:
            print(f"known-good eksik: {missing[:5]}")
            return 1
        def chat_fn(task):
            return f"```python\n{good[task['id']]}\n```"
    else:
        def chat_fn(task):
            return chat_completion(args.base, args.model, task["prompt"],
                                   args.max_tokens)

    result = run_bench(tasks, chat_fn, model=args.model, limit=args.items,
                       timeout=args.timeout)
    s = result["summary"]
    print(f"model={result['model']} total={s['total']} "
          f"passed={s['passed']} failed={s['failed']} "
          f"pass@1={s['pass@1']:.0%}")
    for r in result["results"]:
        if not r["passed"]:
            print(f"  FAIL {r['id']}: {r.get('reason', '')[:200]}")
    if args.out:
        write_result(args.out, result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
