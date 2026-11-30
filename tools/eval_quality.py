"""Kalite eval'i — golden-set prompt'ları gerçek /api/chat'e koşturur,
çıktıları LLM-jüri ile kriter bazlı puanlar.

Anthropic'in "değerlendirme yaklaşımı"nın uyarlaması: tekrarlanan
görevler için golden örnekler yerine kriter listesi (criteria)
kullanılır — jüri her kriteri 0-2 puanlar, eksikleri raporlar.

Kullanım (sunucu :8765 + llama-server :8085 çalışıyor olmalı):
    py -3.12 tools/eval_quality.py                # tüm vakalar
    py -3.12 tools/eval_quality.py --limit 3
    py -3.12 tools/eval_quality.py --model qwen3-coder-next
    py -3.12 tools/eval_quality.py --cases data/eval_cases.json
    py -3.12 tools/eval_quality.py --no-judge     # jüri'siz (sadece kayıt)

Vaka dosyası: tools/eval/eval_cases.json (sürümlü tohum seti;
data/ gitignore'lu olduğundan kullanıcı vakaları --cases ile
verilir) → {"cases": [{id, kind, prompt, criteria: [...]}]}.
Sonuç: data/eval/quality-<ts>.json + konsol.

Not: jüri, yüklü olan modelin kendisidir (llama-server /v1/chat/
completions) — öz-değerlendirme yanlılığı olabilir; farklı model
yüklüyken koşturmak daha sağlıklı sinyal verir.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES_FILE = ROOT / "tools" / "eval" / "eval_cases.json"
EVAL_DIR = ROOT / "data" / "eval"

JUDGE_SYS = """Sen katı ama adil bir çıktı değerlendiricisisin. Sana bir
kullanıcı isteği, asistanın yanıtı ve değerlendirme kriterleri
verilecek. Her kriteri 0-2 puanla (0=yok/yanlış, 1=kısmen, 2=tam).
Yalnızca geçerli JSON döndür:

{"scores": {"<kriter>": 0|1|2, ...}, "verdict": "<tek cümle özet>",
 "missing": ["<eksik kalan nokta>", ...]}

JSON dışında hiçbir şey yazma."""


def _post(url: str, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def chat(base: str, message: str, model: str | None,
         timeout: float = 600) -> dict:
    body = {"message": message, "conversation_id": "eval-quality"}
    if model:
        body["model"] = model
    return _post(f"{base}/api/chat", body, timeout)


def judge(llm_base: str, prompt: str, reply: str,
           criteria: list[str], timeout: float = 300) -> dict:
    """Kriter bazlı puanlama — llama-server OpenAI uyumlu ucu."""
    crit_txt = "\n".join(f"- {c}" for c in criteria)
    user = (f"İSTEK:\n{prompt}\n\nYANIT:\n{reply[:4000]}\n\n"
            f"KRİTERLER:\n{crit_txt}")
    body = {"messages": [
        {"role": "system", "content": JUDGE_SYS},
        {"role": "user", "content": user}],
        "temperature": 0.0, "max_tokens": 600}
    last_exc = None
    for _attempt in range(2):   # tek seferlik retry — 10054 gibi
        try:                    # geçici bağlantı kopmaları için
            r = _post(f"{llm_base}/v1/chat/completions", body, timeout)
            last_exc = None
            break
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            time.sleep(3)
    if last_exc is not None:
        return {"error": f"judge hatası: {last_exc}"}
    try:
        txt = (r.get("choices") or [{}])[0].get("message", {}) \
            .get("content") or ""
        # JSON bloğunu ayıkla (model bazen ```json ile sarar)
        s = txt.find("{")
        e = txt.rfind("}")
        if s >= 0 and e > s:
            return json.loads(txt[s:e + 1])
    except Exception as exc:  # noqa: BLE001
        return {"error": f"judge hatası: {exc}"}
    return {"error": "judge JSON üretemedi", "raw": txt[:300]}


def _score(j: dict) -> tuple[float, float]:
    """(puan, max_puan) — scores'taki sayısal değerleri toplar."""
    scores = j.get("scores") or {}
    vals = [v for v in scores.values()
            if isinstance(v, (int, float))]
    if not vals:
        return 0.0, 0.0
    return float(sum(vals)), float(len(vals) * 2)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    ap.add_argument("--llm", default="http://127.0.0.1:8085",
                    help="jüri için llama-server OpenAI ucu")
    ap.add_argument("--cases", default=str(CASES_FILE))
    ap.add_argument("--model", default=None,
                    help="denenecek model (boş = aktif model)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-judge", action="store_true",
                    help="jüri'siz — sadece ham yanıtları kaydet")
    ap.add_argument("--ids", default="", help="virgüllü case id filtresi")
    args = ap.parse_args()

    data = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    cases = data.get("cases") or []
    if args.ids:
        want = {s.strip() for s in args.ids.split(",") if s.strip()}
        cases = [c for c in cases if c.get("id") in want]
    if args.limit:
        cases = cases[:args.limit]
    if not cases:
        print("Vaka yok — data/eval_cases.json kontrol et")
        return

    print(f"{len(cases)} vaka · model={args.model or 'aktif'} · "
          f"judge={'kapalı' if args.no_judge else args.llm}")
    results = []
    t_all = time.time()
    for i, case in enumerate(cases, 1):
        cid = str(case.get("id") or f"case-{i}")
        prompt = str(case.get("prompt") or "")
        criteria = [str(c) for c in (case.get("criteria") or [])]
        print(f"\n[{i}/{len(cases)}] {cid}: {prompt[:60]}…")
        t0 = time.time()
        try:
            res = chat(args.base, prompt, args.model)
            reply = str(res.get("reply") or "")
            err = res.get("error")
        except Exception as exc:  # noqa: BLE001
            reply, err = "", str(exc)[:200]
        rec = {"id": cid, "kind": case.get("kind"), "prompt": prompt,
               "reply": reply[:2000], "elapsed_s": round(time.time() - t0, 1),
               "error": err}
        if not args.no_judge and reply and criteria:
            j = judge(args.llm, prompt, reply, criteria)
            rec["judge"] = j
            if "error" not in j:
                sc, mx = _score(j)
                rec["score"] = round(100 * sc / mx, 1) if mx else None
        results.append(rec)
        sc = rec.get("score")
        print(f"  → {rec['elapsed_s']}sn" +
              (f" · skor {sc}%" if sc is not None else "") +
              (f" · HATA {err}" if err else ""))
        if j := rec.get("judge"):
            if j.get("missing"):
                print(f"  eksik: {'; '.join(map(str, j['missing'][:3]))}")

    scored = [r["score"] for r in results if r.get("score") is not None]
    summary = {
        "ts": time.time(), "cases": len(results),
        "scored": len(scored),
        "mean_score": round(sum(scored) / len(scored), 1) if scored else None,
        "errors": sum(1 for r in results if r.get("error")),
        "total_s": round(time.time() - t_all, 1),
        "model": args.model or "aktif",
    }
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    out = EVAL_DIR / f"quality-{int(time.time())}.json"
    out.write_text(json.dumps(
        {"summary": summary, "results": results},
        ensure_ascii=False, indent=1), encoding="utf-8")

    print("\n" + "=" * 60)
    print(f"ORTALAMA: {summary['mean_score']}% "
          f"({summary['scored']}/{summary['cases']} puanlı, "
          f"{summary['errors']} hata, {summary['total_s']}sn)")
    for r in results:
        sc = r.get("score")
        mark = f"{sc:5.1f}%" if sc is not None else "  --  "
        print(f"  {mark}  {r['id']}")
    print(f"\nDetay: {out}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
