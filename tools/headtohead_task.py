"""Head-to-head ajan görevi — tek /api/chat çağrısı, uzun timeout.

Kullanım:
    py -3.12 tools/headtohead_task.py --model <model_id> \
        --project <project_id> --prompt-file gorev.txt \
        --conv eval-h2h-30b --out data/eval/h2h-30b.json

Not: /api/chat bloklar; agent run'ları 30+ dk sürebilir — timeout
cömert tutulur. Sonuç JSON'a yazılır (reply, elapsed, hata).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--model", required=True)
    ap.add_argument("--project", required=True)
    ap.add_argument("--prompt-file", required=True)
    ap.add_argument("--conv", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=float, default=7200)
    args = ap.parse_args()

    prompt = Path(args.prompt_file).read_text(encoding="utf-8").strip()
    body = {"message": prompt, "conversation_id": args.conv,
            "project_id": args.project, "model": args.model}
    req = urllib.request.Request(
        f"{args.base}/api/chat", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})

    t0 = time.time()
    print(f"model={args.model} · conv={args.conv} · "
          f"prompt={len(prompt)}kr", flush=True)
    try:
        with urllib.request.urlopen(req, timeout=args.timeout) as r:
            res = json.loads(r.read().decode())
        err = res.get("error")
    except Exception as exc:  # noqa: BLE001
        res, err = {}, f"{type(exc).__name__}: {exc}"
    elapsed = round(time.time() - t0, 1)

    out = {"model": args.model, "project_id": args.project,
           "conversation_id": args.conv, "prompt": prompt,
           "elapsed_s": elapsed, "error": err,
           "reply": str((res or {}).get("reply") or "")[:8000],
           "raw_keys": sorted((res or {}).keys())}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False,
                                         indent=2), encoding="utf-8")
    print(f"bitti: {elapsed}sn · hata={err} · "
          f"reply={len(out['reply'])}kr → {args.out}", flush=True)
    print(out["reply"][:1500], flush=True)


if __name__ == "__main__":
    sys.exit(main())
