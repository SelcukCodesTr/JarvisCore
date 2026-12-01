"""Run otopsisi — biten ajan turlarının deterministik ard-noblemesi.

AgentErrorTaxonomy (arXiv 2509.25370) esinli modüler sınıflandırma:
bulgular taxonomy etiketleriyle raporlanır. LLM attribution'a GÜVENİLMEZ
(Who&When/AgenTracer: SOTA modeller bile <%53 doğruluk) — tüm sinyaller
trajektinin kendisinden deterministik çıkarılır.

Kullanım:
- Canlı: _impl_finish tur sonunda analyze_agent(agent) → journal+meta
- Geriye dönük: tools/run_autopsy.py <run_id|--son N>
"""

from __future__ import annotations

import re
from typing import Any

from .coherence import is_probably_readonly

# Salt-okuma sayılan araçlar — verification_spiral sinyalinde kullanılır.
_READ_TOOLS = {
    "read_file", "list_dir", "grep", "glob", "webfetch", "web_fetch",
    "web_search", "memory_search", "memory_recall", "conv_search",
    "run_command",   # run_command belirsiz — ayrı sayılır aşağıda
}
_WRITE_TOOLS = {
    "write_file", "edit_file", "multi_edit", "apply_patch",
    "create_file", "create_dir", "delete_path", "delete_file",
    "rename_path", "move_path", "artifact_create", "artifact_update",
}
_PATH_KEYS = ("path", "file", "file_path", "target")
_PATH_RE = re.compile(r"([A-Za-z]:[\\/][^\s'\"]+|[\w.\-]+[\\/][\w.\-\\/]+)")


def _tool_of(rec: dict) -> str:
    return str(rec.get("tool") or rec.get("label") or "").strip()


def _args_of(rec: dict) -> str:
    a = rec.get("args")
    if isinstance(a, dict):
        for k in _PATH_KEYS:
            if a.get(k):
                return str(a[k])
        return ""
    return str(a or "")[:200]


def _read_path(rec: dict) -> str:
    """Kayıttan dosya yolu çıkarır (args dict veya string)."""
    a = rec.get("args")
    if isinstance(a, dict):
        for k in _PATH_KEYS:
            if a.get(k):
                return str(a[k]).strip().strip("'\"")
    s = _args_of(rec)
    m = _PATH_RE.search(s)
    return m.group(1) if m else ""


def _is_read(rec: dict) -> bool:
    t = _tool_of(rec)
    if t == "run_command":
        blob = str(rec.get("text") or "") + _args_of(rec)
        return is_probably_readonly(blob)
    return t in _READ_TOOLS


def _is_write(rec: dict) -> bool:
    t = _tool_of(rec)
    if t == "run_command":
        return not _is_read(rec)   # yazma komutu da olabilir — iyimser
    return t in _WRITE_TOOLS


def _features(recs: list[dict]) -> dict[str, Any]:
    reads = writes = cmds = 0
    max_read_streak = cur_streak = 0
    path_reads: dict[str, int] = {}
    err_like = 0
    for r in recs:
        if not isinstance(r, dict):
            continue
        t = _tool_of(r)
        txt = str(r.get("text") or "")
        low = txt.lower()
        if ("hata" in low or "error" in low or "başarısız" in low
                or "not found" in low or "bulunamadı" in low):
            err_like += 1
        if t == "run_command":
            cmds += 1
        if _is_read(r):
            reads += 1
            cur_streak += 1
            max_read_streak = max(max_read_streak, cur_streak)
            p = _read_path(r)
            if p:
                path_reads[p] = path_reads.get(p, 0) + 1
        else:
            cur_streak = 0
        if _is_write(r):
            writes += 1
    return {
        "steps": len(recs), "reads": reads, "writes": writes,
        "commands": cmds, "max_read_streak": max_read_streak,
        "path_reads": path_reads, "error_like": err_like,
    }


# Analiz-tipi istekler: çok okuma + 0 yazma NORMAL sonuçtur
# (teslimat raporun kendisi). verification.spiral yalnızca yazma
# beklentisi olan işlerde anlamlı — aksi halde false-positive.
_ANALYSIS_REQ_RE = re.compile(
    r"analiz|incele|inceleme|rapor|özet|değerlendir|gözden geçir|"
    r"anlat|açıkla|listele|göster|öner", re.I)
_WRITE_REQ_RE = re.compile(
    r"oluştur|yaz|düzenle|ekle|sil|güncelle|değiştir|geliştir|"
    r"tamamla|ilerlet|implement|fix|düzelt|yap\b", re.I)


def _classify(f: dict[str, Any], *, judge_missing: Any = None,
              segments: int = 0, ctx_peak: int = 0,
              ctx_limit: int = 0, unparsed: int = 0,
              tool_calls: int | None = None,
              final: bool = True,
              request: str = "") -> list[str]:
    """Deterministik taxonomy etiketleri — şiddet sırasına dizili."""
    tags: list[str] = []
    if tool_calls == 0 and final:
        tags.append("action.zero_tool")
    _analysis_only = bool(_ANALYSIS_REQ_RE.search(request)
                          and not _WRITE_REQ_RE.search(request))
    if (f["reads"] >= 8 and f["writes"] == 0 and not _analysis_only
            and (judge_missing or f["max_read_streak"] >= 6)):
        tags.append("verification.spiral")
    churn = {p: n for p, n in f["path_reads"].items() if n >= 3}
    if churn:
        tags.append("memory.read_churn")
    if segments >= 8:
        tags.append("system.segment_storm")
    if ctx_limit and ctx_peak / ctx_limit >= 0.75:
        tags.append("system.ctx_pressure")
    if unparsed:
        tags.append("action.unparsed_blocks")
    if f["error_like"] and f["steps"] and \
            f["error_like"] / f["steps"] >= 0.4:
        tags.append("action.tool_error_rate")
    return tags


def _verdict(tags: list[str]) -> str:
    if not tags:
        return "temiz"
    head = tags[0]
    return {
        "action.zero_tool": "Model hiçbir araç çağırmadan final verdi",
        "verification.spiral": "Doğrulama sarmalı — çok okuma, "
                               "az/yok yazma; jüri 'eksik' dedi ama "
                               "model yakınsamadı",
        "memory.read_churn": "Aynı dosyalar tekrar tekrar okundu — "
                             "read-cache/coherence ledger adayı",
        "system.segment_storm": "Çok sayıda segment — görev tek "
                                "seferde bitmedi, bağlam parçalandı",
        "system.ctx_pressure": "Bağlam %75+ doldu — compact "
                               " Baskısı yakın",
        "action.unparsed_blocks": "Parse edilemeyen tool blokları "
                                  "vardı",
        "action.tool_error_rate": "Araç çıktılarının büyük kısmı "
                                  "hata içeriyor",
    }.get(head, head)


def analyze_agent(agent: dict | None) -> dict[str, Any]:
    """Canlı tur sonu — agent dict'inden (tool_outputs zengin) analiz.

    Dönüş: {"features":…, "tags":[…], "verdict":…, "detail":{…}}
    tags boşsa sağlıklı run — journal'a yazmaya değmez.
    """
    agent = agent or {}
    recs = [o for o in (agent.get("tool_outputs") or [])
            if isinstance(o, dict)]
    # tool_outputs'ta 'tool'/'args'/'text' var; _features 'label'
    # da kabul eder — normalize et.
    norm = [{"tool": o.get("tool"), "args": o.get("args"),
             "text": o.get("text")} for o in recs]
    f = _features(norm)
    dod = agent.get("dod") or {}
    tags = _classify(
        f,
        judge_missing=dod.get("judge_missing"),
        segments=int(agent.get("segments") or 0),
        ctx_peak=int(agent.get("ctx_peak") or 0),
        ctx_limit=int(agent.get("ctx_limit") or 0),
        unparsed=int(agent.get("unparsed_tool_blocks") or 0),
        tool_calls=int(agent.get("tool_calls") or 0),
        final=bool(agent.get("final", True)))
    churn = sorted(((p, n) for p, n in f["path_reads"].items()
                    if n >= 3), key=lambda x: -x[1])[:5]
    return {
        "features": {k: v for k, v in f.items() if k != "path_reads"},
        "tags": tags,
        "verdict": _verdict(tags),
        "detail": {
            "read_tools": f["reads"], "write_tools": f["writes"],
            "max_read_streak": f["max_read_streak"],
            "repeat_reads": [{"path": p, "n": n} for p, n in churn],
            "judge_missing": bool(dod.get("judge_missing")),
            "judge_rounds": dod.get("judge_rounds"),
            "ack_nudge": dod.get("ack_nudge"),
            "segments": int(agent.get("segments") or 0),
            "ctx_peak": int(agent.get("ctx_peak") or 0),
            "unparsed": int(agent.get("unparsed_tool_blocks") or 0),
        },
    }


def analyze_run(run: dict | None,
                journal_steps: list[dict] | None = None
                ) -> dict[str, Any]:
    """Geriye dönük — agentruns kaydından analiz.

    agentruns.json adım saklamaz; ``journal_steps`` verilirse
    (tools/run_autopsy.py journal.jsonl'den run penceresine göre
    süzer) adım özellikleri ondan hesaplanır — read_churn dahil.
    Verilmezse yalnız meta'dan sınıflandırma yapılır (steps=0,
    zero_tool etiketi BASILMAZ — tool_calls bilinmiyor).
    """
    run = run or {}
    steps = ((run.get("timeline") or {}).get("steps")) or []
    if journal_steps:
        recs = journal_steps
    else:
        recs = [{"tool": s.get("label"), "text": s.get("detail") or ""}
                for s in steps if isinstance(s, dict)]
    f = _features(recs)
    meta = run.get("meta") or {}
    dod = meta.get("dod") or {}
    mc = meta.get("microcompact") or {}
    tags = _classify(
        f,
        judge_missing=dod.get("judge_missing"),
        segments=int(meta.get("segments") or 0),
        ctx_peak=int(meta.get("ctx_peak") or 0),
        ctx_limit=int(meta.get("ctx_limit") or 0),
        unparsed=0,
        tool_calls=(int(run["tool_calls"])
                    if run.get("tool_calls") is not None else None),
        final=run.get("status") == "done",
        request=str(run.get("message") or ""))
    return {
        "run_id": run.get("id"),
        "status": run.get("status"),
        "features": {k: v for k, v in f.items() if k != "path_reads"},
        "tags": tags,
        "verdict": _verdict(tags),
        "detail": {
            "read_tools": f["reads"], "write_tools": f["writes"],
            "commands": f["commands"],
            "max_read_streak": f["max_read_streak"],
            "repeat_reads": [{"path": p, "n": n} for p, n in
                             sorted(((p, n) for p, n in
                                     f["path_reads"].items() if n >= 3),
                                    key=lambda x: -x[1])[:5]],
            "judge_missing": bool(dod.get("judge_missing")),
            "judge_rounds": dod.get("judge_rounds"),
            "ack_nudge": dod.get("ack_nudge"),
            "microcompact": mc,
            "checkpoint": meta.get("checkpoint"),
        },
    }
