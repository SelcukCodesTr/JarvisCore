"""Ajan çalışması adım/sonuç raporu yardımcıları — saf dönüşümler.

Bu modül diske yazmaz, ağa çıkmaz; yalnızca ``agentruns`` kayıtlarındaki
``progress`` adımlarını ve dışarıdan gelen olayları UI'ın gösterebileceği
zaman çizelgesi / sonuç kartına çevirir. Dosya yazma tek yerde toplanır:
``to_card_html`` yalnızca kaçışlı (escaped) HTML üretir.
"""

from __future__ import annotations

import html
from dataclasses import asdict, dataclass
from typing import Any

# Araç anahtarı → kullanıcıya gösterilecek Türkçe etiket.
_TOOL_LABELS: dict[str, str] = {
    "file_read": "Dosya okundu",
    "read_file": "Dosya okundu",
    "file_write": "Dosya yazıldı",
    "write_file": "Dosya yazıldı",
    "file_edit": "Dosya düzenlendi",
    "edit_file": "Dosya düzenlendi",
    "apply_patch": "Yama uygulandı",
    "file_delete": "Dosya silindi",
    "cmd": "Komut çalıştırıldı",
    "command": "Komut çalıştırıldı",
    "shell": "Komut çalıştırıldı",
    "bash": "Komut çalıştırıldı",
    "web_search": "Web araması",
    "websearch": "Web araması",
    "search": "Web araması",
    "web_fetch": "Web sayfası okundu",
    "webfetch": "Web sayfası okundu",
    "fetch": "Web sayfası okundu",
    "test": "Test çalıştırıldı",
    "run_tests": "Test çalıştırıldı",
    "pytest": "Test çalıştırıldı",
    "git": "Git işlemi",
    "memory": "Hafıza güncellendi",
    "image": "Görsel üretildi",
    "video": "Video üretildi",
    "tts": "Ses üretildi",
    "stt": "Ses tanındı",
    "ask_user": "Kullanıcıya soruldu",
    "think": "Düşünüldü",
}

# Durum değerlerinin kanonik karşılıkları.
_STATUS_MAP: dict[str, str] = {
    "ok": "done", "success": "done", "done": "done", "complete": "done",
    "error": "failed", "fail": "failed", "failed": "failed",
    "cancel": "cancelled", "canceled": "cancelled", "cancelled": "cancelled",
    "skip": "skipped", "skipped": "skipped",
    "run": "running", "running": "running",
    "pending": "pending", "queued": "pending",
}

# Bir adımın başlangıç/bitiş zamanı için kabul edilen alan adları.
_START_KEYS = ("started_ts", "start_ts", "started_at", "started", "start", "t0")
_END_KEYS = ("ended_ts", "end_ts", "ended_at", "ended", "end", "ts", "t1")

_FILE_TOOLS = {
    "file_read", "read_file", "file_write", "write_file", "file_edit",
    "edit_file", "multi_edit", "apply_patch", "file_delete",
    "delete_file", "file_patch",
}
_TEST_TOOLS = {"test", "run_tests", "pytest", "unittest", "bash_test"}
_SOURCE_TOOLS = {"web_search", "websearch", "web_fetch", "webfetch",
                 "fetch", "search", "source"}


def _num(value: Any) -> float | None:
    """Sayıya çevrilebilir değeri float döner; bozuksa None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _int(value: Any, default: int = 0) -> int:
    n = _num(value)
    return int(n) if n is not None else default


def _first(mapping: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for k in keys:
        v = mapping.get(k)
        if v is not None:
            return v
    return None


def step_label(tool: Any) -> str:
    """Araç anahtarını insan okur Türkçe etikete çevirir."""
    key = str(tool or "").strip().lower()
    if not key:
        return "Adım"
    if key in _TOOL_LABELS:
        return _TOOL_LABELS[key]
    # Bilinmeyen araç: file_read → "File read" gibisi.
    clean = key.replace("_", " ").replace("-", " ").strip()
    return clean[:1].upper() + clean[1:] if clean else "Adım"


def format_duration(ms: Any) -> str:
    """Milisaniyeyi kısa insan metnine çevirir (None → '—')."""
    value = _num(ms)
    if value is None:
        return "—"
    if value < 1:
        return "0 ms"
    if value < 1000:
        return f"{int(round(value))} ms"
    seconds = value / 1000.0
    if seconds < 60:
        return f"{seconds:.1f} sn".replace(".", ",")
    mins = int(seconds // 60)
    rest = int(round(seconds % 60))
    return f"{mins} dk {rest} sn" if rest else f"{mins} dk"


@dataclass
class ToolStep:
    """Zaman çizelgesindeki tek adım — UI sözleşmesi."""

    tool: str = ""
    label: str = ""
    status: str = "done"
    started_ts: float | None = None
    ended_ts: float | None = None
    duration_ms: float | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def make_step(raw: Any) -> dict[str, Any]:
    """Bir progress/olay kaydını ``ToolStep`` sözlüğüne normalize eder.

    Bozuk alanlar sessizce yok sayılır; hiçbir zaman hata fırlatmaz.
    """
    if not isinstance(raw, dict):
        raw = {"tool": "" if raw is None else str(raw)}
    tool = str(raw.get("tool") or raw.get("name") or raw.get("kind") or "")

    status_raw = raw.get("status")
    status = _STATUS_MAP.get(str(status_raw or "").strip().lower(), "")
    if not status:
        status = "done"
    if raw.get("skipped"):
        status = "skipped"
    if raw.get("cancelled") or raw.get("canceled"):
        status = "cancelled"

    started = _num(_first(raw, _START_KEYS))
    ended = _num(_first(raw, _END_KEYS))
    duration = _num(raw.get("duration_ms") or raw.get("duration"))
    if duration is None and started is not None and ended is not None:
        duration = (ended - started) * 1000.0 if ended >= started else 0.0
    if duration is not None:
        duration = round(max(0.0, duration), 3)  # kayan nokta gürültüsünü kırp

    detail = (raw.get("detail") or raw.get("out") or raw.get("summary")
              or raw.get("error") or "")
    return ToolStep(
        tool=tool[:60],
        label=str(raw.get("label") or step_label(tool)),
        status=status,
        started_ts=started,
        ended_ts=ended,
        duration_ms=duration,
        detail=str(detail)[:300],
    ).to_dict()


def build_timeline(run: Any, events: list[dict] | None = None) -> dict[str, Any]:
    """Çalışma kaydı + ek olaylardan zaman çizelgesi üretir.

    ``progress`` adımları ({tool, out, round, ts}) ve isteğe bağlı ``events``
    aynı şemaya çevrilir; iki zaman damgası varsa süre otomatik türetilir.
    Bozuk kayıtlar (dict değil, progress list değil, vb.) boş çizelge olur.
    """
    rec = run if isinstance(run, dict) else {}
    progress = rec.get("progress")
    if not isinstance(progress, list):
        progress = []
    extra = events if isinstance(events, list) else []

    steps: list[dict[str, Any]] = []
    for raw in list(progress) + list(extra):
        try:
            step = make_step(raw)
        except Exception:
            continue
        if isinstance(step, dict):
            steps.append(step)

    durations = [s["duration_ms"] for s in steps
                 if isinstance(s.get("duration_ms"), (int, float))]
    elapsed = int(round(sum(durations))) if durations else 0
    totals = {"n": len(steps), "elapsed_ms": elapsed}
    return {
        "run_id": str(rec.get("id") or ""),
        "status": str(rec.get("status") or ""),
        "steps": steps,
        "n": totals["n"],
        "elapsed_ms": elapsed,
        "totals": totals,
    }


def build_result_report(events: list[dict],
                        stats: dict | None = None) -> dict[str, Any]:
    """Olaylardan sonuç kartı metriklerini toplar.

    Dosya değişiklikleri, testler, uyarılar, kaynaklar ve kullanılan
    araçlar sayılır; değişen dosya adları tekilleştirilir. ``stats``
    içinde gelen açık değerler sezgisel sayımların üzerine yazılır.
    """
    evs = events if isinstance(events, list) else []
    override = stats if isinstance(stats, dict) else {}

    changed: list[str] = []
    tools: set[str] = set()
    file_events = 0
    tests = 0
    warnings = 0
    sources = 0

    for ev in evs:
        if not isinstance(ev, dict):
            continue
        kind = str(ev.get("kind") or ev.get("type") or "").strip().lower()
        tool = str(ev.get("tool") or "").strip().lower()
        data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        if tool:
            tools.add(tool)

        raw_files = (data.get("changed_files") or ev.get("changed_files")
                     or data.get("files") or ev.get("files") or [])
        if isinstance(raw_files, str):
            raw_files = [raw_files]
        if isinstance(raw_files, (list, tuple)):
            for p in raw_files:
                name = str(p).strip()
                if name and name not in changed:
                    changed.append(name)

        is_file = (kind in {"file_change", "file_write", "file_edit",
                            "file_delete", "apply_patch"}
                   or tool in _FILE_TOOLS or bool(data.get("file_path")))
        if is_file:
            file_events += 1

        if kind in {"test", "test_run", "tests"} or tool in _TEST_TOOLS:
            n = _num(data.get("test_count") or ev.get("test_count"))
            tests += int(n) if n is not None else 1
        elif data.get("tests") is not None:
            tests += max(0, _int(data.get("tests")))

        if (kind in {"warning", "warn"} or str(ev.get("level") or "").lower()
                == "warning"):
            n = _num(data.get("warnings") or ev.get("warnings"))
            warnings += int(n) if n is not None else 1

        if kind in {"source", "websearch", "webfetch"} or tool in _SOURCE_TOOLS:
            src = data.get("sources") or ev.get("sources")
            if isinstance(src, (list, tuple)):
                sources += len(src)
            else:
                sources += 1

    files = len(changed) if changed else file_events

    # Açık stats değerleri varsa sezgisel sayımların üzerine yaz.
    for key in ("files", "tests", "warnings", "sources", "tools"):
        if key not in override:
            continue
        value = override[key]
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            continue
        if key == "files":
            files = max(0, _int(value))
        elif key == "tests":
            tests = max(0, _int(value))
        elif key == "warnings":
            warnings = max(0, _int(value))
        elif key == "sources":
            sources = max(0, _int(value))
    tools_count = max(0, _int(override["tools"])) if (
        "tools" in override and not isinstance(override["tools"], bool)
        and isinstance(override["tools"], (int, float, str))
    ) else len(tools)

    extra_files = override.get("changed_files")
    if isinstance(extra_files, (list, tuple)):
        for p in extra_files:
            name = str(p).strip()
            if name and name not in changed:
                changed.append(name)
    elif isinstance(extra_files, str) and extra_files.strip():
        if extra_files.strip() not in changed:
            changed.append(extra_files.strip())

    if "undo_available" in override:
        undo = bool(override["undo_available"])
    else:
        undo = files > 0

    return {
        "files": files,
        "tests": tests,
        "warnings": warnings,
        "sources": sources,
        "tools": tools_count,
        "changed_files": changed,
        "text": f"✅ {files} dosya · {tests} test · {warnings} uyarı",
        "undo_available": undo,
    }


def to_card_html(report: Any) -> str:
    """Raporu UI için güvenli (HTML-kaçışlı) kart parçasına çevirir."""
    r = report if isinstance(report, dict) else {}

    def esc(value: Any) -> str:
        return html.escape(str(value if value is not None else ""), quote=True)

    names = r.get("changed_files")
    if not isinstance(names, (list, tuple)):
        names = []
    items = "".join(f"<li>{esc(n)}</li>" for n in names[:20])
    file_list = f"<ul>{items}</ul>" if items else ""
    undo = ("<span class='undo'>Geri alınabilir</span>"
            if r.get("undo_available") else "")
    return (
        f"<div class='run-report'>"
        f"<div class='summary'>{esc(r.get('text') or 'Özet yok')}</div>"
        f"<div class='metrics'>Dosya: {esc(r.get('files', 0))} · "
        f"Test: {esc(r.get('tests', 0))} · "
        f"Uyarı: {esc(r.get('warnings', 0))} · "
        f"Kaynak: {esc(r.get('sources', 0))} · "
        f"Araç: {esc(r.get('tools', 0))}</div>"
        f"{file_list}{undo}</div>"
    )
