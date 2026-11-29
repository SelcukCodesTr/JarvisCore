"""Medya hafızası + bakım — üretim geçmişi, disk istatistiği, arşivleme.

- `record(job)`: biten medya işini `data/media_history.jsonl`'e yazar
  (prompt, kind, parametreler, süre, sonuç) — "geçen sefer nasıl
  üretmiştin" sorusunun cevabı.
- `suggest(prompt)`: benzer başarılı işin parametrelerini döndürür.
- `disk_stats()`: çıktı köklerinin toplam dosya/boyut bilançosu.
- `prune(days)`: `days` günden eski çıktıları `<kök>/_arsiv/` altına
  taşır (SİLMEZ — organizasyon; disk alanı için kullanıcı _arsiv'i
  kendisi temizleyebilir). Gece vardiyası ve panel butonu aynı
  fonksiyonu kullanır.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
HIST_FILE = DATA / "media_history.jsonl"
MEDIA_ROOT = Path(r"E:\JarvisCoreModels")
OUT_ROOTS = [MEDIA_ROOT / "out",
             MEDIA_ROOT / "audio" / "out",
             MEDIA_ROOT / "video" / "out"]
ARCHIVE_DIRNAME = "_arsiv"
HIST_KEEP = 400_000      # ~400KB'ta yarıya budanır

_STOP = {"ve", "ile", "için", "bir", "bu", "şu", "da", "de", "mi",
         "the", "a", "an", "of", "in", "on", "for", "and", "or",
         "yap", "oluştur", "olustur", "çiz", "ciz", "video", "görsel",
         "gorsel", "resim", "image", "birkaç", "birkaç tane"}
_TOKEN_RE = re.compile(r"[a-zçğıöşüâîû0-9_]{3,}", re.I)


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall((text or "").lower())
            if t not in _STOP}


# -- geçmiş -----------------------------------------------------------------

def record(job: dict) -> None:
    """Biten media işini geçmişe ekler (done/error/cancelled)."""
    try:
        status = job.get("status")
        if status not in ("done", "error", "cancelled"):
            return
        ok = status == "done"
        rec = {
            "ts": time.time(),
            "kind": job.get("kind") or "video",
            "prompt": str(job.get("prompt") or "")[:300],
            "ok": ok,
            "out": str(job.get("out") or "")[:400],
            "duration_s": (round(float(job.get("finished_at") or 0)
                                 - float(job.get("started_at") or 0), 1)
                           if job.get("finished_at") else None),
            "params": job.get("params") or {},
            "error": str((job.get("result") or {}).get("error")
                         or "")[:200] if not ok else "",
        }
        HIST_FILE.parent.mkdir(parents=True, exist_ok=True)
        with HIST_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if HIST_FILE.stat().st_size > HIST_KEEP:
            lines = HIST_FILE.read_text(encoding="utf-8").splitlines()
            HIST_FILE.write_text("\n".join(lines[-2000:]) + "\n",
                                 encoding="utf-8")
    except Exception:  # noqa: BLE001 — geçmiş kaydı opsiyonel
        pass


def recent(limit: int = 20) -> list[dict]:
    """En yeni `limit` geçmiş kaydı (yeniden eskiye)."""
    try:
        lines = HIST_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in reversed(lines[-limit * 3:]):
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
        if len(out) >= limit:
            break
    return out


def suggest(prompt: str, *, kind: str | None = None) -> dict | None:
    """Benzer başarılı işin parametrelerini döndürür — token
    kapsama ≥%60 ve kind eşleşmesi (kind verilmişse)."""
    q = _tokens(prompt)
    if len(q) < 2:
        return None
    best, best_cov = None, 0.0
    for r in recent(60):
        if not r.get("ok"):
            continue
        if kind and r.get("kind") != kind:
            continue
        pt = _tokens(str(r.get("prompt") or ""))
        if not pt:
            continue
        cov = len(q & pt) / len(q)
        if cov >= 0.6 and cov > best_cov:
            best, best_cov = r, cov
    if not best:
        return None
    return {"prompt": best.get("prompt"), "kind": best.get("kind"),
            "params": best.get("params") or {},
            "duration_s": best.get("duration_s"),
            "ts": best.get("ts")}


# -- disk -------------------------------------------------------------------

def _iter_files(root: Path):
    try:
        for f in root.rglob("*"):
            if f.is_file():
                yield f
    except OSError:
        return


_DISK_CACHE: dict[str, Any] = {"t": 0.0, "stats": {}}
_DISK_TTL = 300.0     # sn — rglob taraması pahalı, öneri motoru sık çağırır


def disk_stats() -> dict[str, Any]:
    """Çıktı köklerinin toplam dosya sayısı + byte (5dk önbellekli)."""
    now = time.time()
    if now - _DISK_CACHE["t"] < _DISK_TTL and _DISK_CACHE["stats"]:
        return _DISK_CACHE["stats"]
    count = total = 0
    for root in OUT_ROOTS:
        if not root.exists():
            continue
        for f in _iter_files(root):
            if ARCHIVE_DIRNAME in f.parts:
                continue
            try:
                total += f.stat().st_size
                count += 1
            except OSError:
                continue
    stats = {"files": count, "bytes": total}
    _DISK_CACHE["t"], _DISK_CACHE["stats"] = now, stats
    return stats


def prune(days: int = 30, *, dry_run: bool = False) -> dict[str, Any]:
    """`days` günden eski dosyaları `<kök>/_arsiv/` altına taşır.

    Alt dizin yapısı korunur; `_arsiv` içindeki dosyalar tekrar
    taşınmaz. Silme YOK — yalnızca taşıma."""
    cutoff = time.time() - max(1, int(days)) * 86400
    moved = nbytes = 0
    errors = 0
    for root in OUT_ROOTS:
        if not root.exists():
            continue
        arch = root / ARCHIVE_DIRNAME
        for f in _iter_files(root):
            if ARCHIVE_DIRNAME in f.parts:
                continue
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_mtime >= cutoff:
                continue
            rel = f.relative_to(root)
            dest = arch / rel
            if dry_run:
                moved += 1
                nbytes += st.st_size
                continue
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(dest))
                moved += 1
                nbytes += st.st_size
            except OSError:
                errors += 1
    return {"moved": moved, "bytes": nbytes, "errors": errors,
            "days": int(days), "dry_run": dry_run}
