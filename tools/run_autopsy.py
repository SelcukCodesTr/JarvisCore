"""Run otopsisi CLI — agentruns.json üzerinden geriye dönük analiz.

Kullanım:
    py tools/run_autopsy.py                 # son 5 run
    py tools/run_autopsy.py --son 10
    py tools/run_autopsy.py <run_id>        # tek run
    py tools/run_autopsy.py --hepsi         # tüm run'lar (özet)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from marjio.core import runautopsy  # noqa: E402

RUNS = ROOT / "data" / "agentruns.json"
JOURNAL = ROOT / "data" / "journal.jsonl"

# journal "tool" kind özeti → araç adı eşlemesi (okuma/yazma ayrımı
# runautopsy._is_read/_is_write içinde yapılır; burada yalnız etiket).
_JOURNAL_TOOL = {
    "Dosya okundu": "read_file",
    "Klasör listelendi": "list_dir",
    "Komut çalıştı": "run_command",
    "Dosya yazıldı": "write_file",
    "Dosya düzenlendi": "edit_file",
    "Dosya silindi": "delete_file",
    "Dosya taşındı": "move_path",
    "Dosya yeniden adlandırıldı": "rename_path",
    "Klasör oluşturuldu": "create_dir",
    "Dosya silme": "delete_file",
}


def _journal() -> list[dict]:
    """journal.jsonl'i oku (büyük olabilir — tek seferlik)."""
    if not JOURNAL.exists():
        return []
    out = []
    try:
        with open(JOURNAL, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if isinstance(e, dict):
                    out.append(e)
    except Exception:
        return []
    return out


def _journal_steps(run: dict, journal: list[dict]) -> list[dict]:
    """Run penceresine (started_at..ended_at) giren tool kayıtlarını
    runautopsy'nin beklediği {tool, args, text} kayıtlarına çevirir."""
    t0 = run.get("started_at") or run.get("created_at") or 0
    t1 = run.get("ended_at") or 0
    # run hâlâ açık olabilir — pencereyi geniş tut
    t1 = t1 or (t0 + 3600 * 4)
    pid = run.get("project_id")
    out = []
    for e in journal:
        ts = e.get("ts") or 0
        if ts and (ts < t0 - 2 or ts > t1 + 2):
            continue
        ep = e.get("project_id")
        if pid and ep and ep != pid:
            continue
        if e.get("kind") not in ("tool", "file_change"):
            continue
        summ = str(e.get("summary") or "")
        tool = None
        for pref, name in _JOURNAL_TOOL.items():
            if summ.startswith(pref):
                tool = name
                break
        if not tool:
            continue
        data = e.get("data") or {}
        path = data.get("path") or data.get("file") or ""
        cmd = data.get("command") or ""
        if tool == "run_command" and not cmd:
            # özet "Komut çalıştı: <cmd>" içerebilir
            cmd = summ.split(":", 1)[1].strip() if ":" in summ else ""
        args = {"path": path} if path else ({"command": cmd} if cmd else {})
        # run_command için komut metni _CMD_READ_RE eşleşmesine girsin
        text = cmd if (tool == "run_command" and cmd) else \
            str(e.get("detail") or "")[:400]
        out.append({"tool": tool, "args": args, "text": text})
    out.sort(key=lambda r: 0)  # journal zaten sıralı
    return out


def _load() -> list[dict]:
    if not RUNS.exists():
        return []
    try:
        d = json.loads(RUNS.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(d, dict):
        for k in ("runs", "items", "entries"):
            v = d.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):      # {"runs": {id: run}}
                return list(v.values())
        return list(d.values())
    return d if isinstance(d, list) else []


def _pick(runs: list[dict], spec: str) -> dict | None:
    """'son', 'son2', run-id veya index → run kaydı."""
    if spec == "son":
        return runs[0] if runs else None
    if spec == "son2":
        return runs[1] if len(runs) > 1 else None
    if spec.isdigit():
        i = int(spec)
        return runs[i] if 0 <= i < len(runs) else None
    for r in runs:
        if str(r.get("id")) == spec:
            return r
    return None


def _diff(ra: dict, rb: dict, journal: list[dict]) -> str:
    """İki run'ın otopsi karşılaştırması — regresyon kanıtı."""
    fa = runautopsy.analyze_run(ra, journal_steps=_journal_steps(ra, journal))
    fb = runautopsy.analyze_run(rb, journal_steps=_journal_steps(rb, journal))
    A, B = fa["features"], fb["features"]
    da, db = fa["detail"], fb["detail"]
    keys = [("adım", "steps"), ("oku", "reads"), ("yaz", "writes"),
            ("komut", "commands"), ("max_oku_serisi", "max_read_streak")]
    lines = [f"A {fa.get('run_id','?')}: {_fmt_one(fa)}",
             f"B {fb.get('run_id','?')}: {_fmt_one(fb)}", ""]
    for label, k in keys:
        va, vb = A.get(k, da.get(label) or 0), B.get(k, da.get(label) or 0)
        mark = ("<" if isinstance(vb, (int, float))
                and isinstance(va, (int, float)) and vb < va else
                (">" if isinstance(vb, (int, float))
                 and isinstance(va, (int, float)) and vb > va else "="))
        lines.append(f"  {label:>14}: A={va}  B={vb}  {mark}")
    for k in ("ctx_peak",):
        va, vb = da.get(k) or A.get("ctx_peak"), db.get(k) or B.get("ctx_peak")
        if va or vb:
            lines.append(f"  {k:>14}: A={va}  B={vb}")
    ta, tb = set(fa.get("tags") or []), set(fb.get("tags") or [])
    lines.append(f"  tags: A={sorted(ta) or 'temiz'}  B={sorted(tb) or 'temiz'}"
                 + (f"  (kalkan: {sorted(ta - tb)})" if ta - tb else "")
                 + (f"  (yeni: {sorted(tb - ta)})" if tb - ta else ""))
    # basit karar: adım azaldı + tag azaldıysa iyileşme
    better = (B.get("steps", 0) < A.get("steps", 0)
              and len(tb) <= len(ta))
    worse = (B.get("steps", 0) > A.get("steps", 0) * 1.5
             or len(tb) > len(ta))
    verdict = "İYİLEŞME" if better and not worse else \
              ("KÖTÜLEŞME" if worse else "NÖTR")
    lines.append(f"  karar: {verdict}")
    return "\n".join(lines)


def _fmt_one(rep: dict) -> str:
    f = rep["features"]
    return (f"adım={f['steps']} oku={f['reads']} yaz={f['writes']} "
            f"komut={f['commands']} tags={rep['tags'] or ['temiz']}")


def _fmt(rep: dict) -> str:
    f, d = rep["features"], rep["detail"]
    lines = [
        f"run {rep.get('run_id','?')} [{rep.get('status','?')}]",
        f"  adım={f['steps']} oku={d.get('read_tools', f['reads'])} "
        f"yaz={d.get('write_tools', f['writes'])} "
        f"komut={d.get('commands', f['commands'])} "
        f"max_oku_serisi={f['max_read_streak']}",
        f"  tags={rep['tags'] or ['temiz']}",
        f"  verdict: {rep['verdict']}",
    ]
    if d.get("repeat_reads"):
        lines.append("  tekrar okunanlar: " + ", ".join(
            f"{r['path']}×{r['n']}" for r in d["repeat_reads"]))
    bits = []
    if d.get("judge_missing"):
        bits.append(f"jüri_eksik(tur={d.get('judge_rounds')})")
    if d.get("ack_nudge"):
        bits.append(f"ack_nudge={d['ack_nudge']}")
    if d.get("segments"):
        bits.append(f"segment={d['segments']}")
    if d.get("ctx_peak"):
        bits.append(f"ctx_peak={d['ctx_peak']}")
    if bits:
        lines.append("  " + " · ".join(bits))
    return "\n".join(lines)


def main() -> int:
    args = sys.argv[1:]
    runs = _load()
    if not runs:
        print("agentruns.json bulunamadı/boş")
        return 1
    # en yeni önce — created_at'a göre
    runs = sorted(runs, key=lambda r: r.get("created_at") or 0,
                  reverse=True)
    if "--hepsi" in args:
        sel = runs
    elif args and args[0].startswith("--son"):
        n = int(args[0].split("=")[-1]) if "=" in args[0] else \
            (int(args[1]) if len(args) > 1 else 5)
        sel = runs[:n]
    elif args and not args[0].startswith("--"):
        rid = args[0]
        sel = [r for r in runs if str(r.get("id")) == rid]
        if not sel:
            print(f"run bulunamadı: {rid}")
            return 1
    else:
        sel = runs[:5]
    journal = _journal()
    if "--diff" in args:
        i = args.index("--diff")
        rest = [a for a in args[i + 1:] if not a.startswith("--")]
        if len(rest) < 2:
            print("kullanım: run_autopsy.py --diff <runA|son> <runB|son2>")
            return 1
        ra, rb = _pick(runs, rest[0]), _pick(runs, rest[1])
        if not ra or not rb:
            print("run bulunamadı")
            return 1
        print(_diff(ra, rb, journal))
        return 0
    for r in sel:
        steps = _journal_steps(r, journal)
        print(_fmt(runautopsy.analyze_run(r, journal_steps=steps)))
        print("-" * 60)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
