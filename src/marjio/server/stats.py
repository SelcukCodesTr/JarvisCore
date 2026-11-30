"""Proje istatistik yardımcıları — app.py'den çıkarıldı (C9).

`_loc_count` kaynak-satır sayacı (5 dk önbellek) ve `_test_stats`
pytest geçmişi özeti (60 sn önbellek, `data/test_history.jsonl`).
app.py `from .stats import ...` ile yeniden dışa aktarır —
`_srv._loc_count`/`_srv._test_stats` çağrı-anı çözümü korunur.

`DATA` app modülünden ÇAĞRI ANINDA alınır — testler `srv.DATA`'yı
yeniden bağlar.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

_LOC_CACHE: dict[str, Any] = {"ts": 0.0, "count": 0}
_TESTS_CACHE: dict[str, Any] = {"ts": 0.0, "stats": {}}


def _loc_count() -> int:
    """Kaynak kodu satır sayısı — 5 dk'da bir yeniden sayılır."""
    if time.time() - _LOC_CACHE["ts"] < 300 and _LOC_CACHE["count"]:
        return _LOC_CACHE["count"]
    try:
        total = 0
        for p in (Path(__file__).resolve().parents[2]).rglob("*"):
            if p.suffix in (".py",) and "__pycache__" not in str(p) \
                    and p.is_file():
                lines = None
                for _try in range(2):
                    try:
                        lines = sum(1 for _ in
                                    p.open(encoding="utf-8",
                                           errors="replace"))
                        break
                    except OSError:
                        if _try == 0:
                            time.sleep(0.05)   # yazım anında kilitli
                        # ikinci denemede de olmazsa dosya atlanır
                if lines is not None:
                    total += lines
        _web = Path(__file__).resolve().parents[1] / "web"
        for pat in ("*.html", "*.css"):
            for f in _web.glob(pat):
                if f.is_file():
                    total += sum(1 for _ in
                                 f.open(encoding="utf-8",
                                        errors="replace"))
        jsdir = _web / "js"
        if jsdir.is_dir():
            for f in jsdir.glob("*.js"):
                total += sum(1 for _ in
                             f.open(encoding="utf-8", errors="replace"))
        _LOC_CACHE.update(ts=time.time(), count=total)
        return total
    except OSError:
        return _LOC_CACHE["count"]


def _test_stats() -> dict:
    """pytest geçmişi — tests/conftest.py her koşuda JSONL'e yazar."""
    if time.time() - _TESTS_CACHE["ts"] < 60:
        return _TESTS_CACHE["stats"]
    from marjio.server import app as _srv  # noqa: PLC0415 — tembel
    path = _srv.DATA / "test_history.jsonl"
    total = passed = failed = runs = red = 0
    full_runs = full_red = 0
    green_streak = 0
    last: dict[str, Any] | None = None
    # "Tam süit" eşiği — hedefli/mini koşular (total<500) sayaçları
    # şişiriyordu; kırmızı/yeşil seri yalnız gerçek süitlerde sayılır
    _FULL_MIN = 500
    try:
        for line in path.read_text(encoding="utf-8").splitlines()[-200:]:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            runs += 1
            total += r.get("total", 0)
            passed += r.get("passed", 0)
            failed += r.get("failed", 0) + r.get("errors", 0)
            if (r.get("failed", 0) + r.get("errors", 0)) > 0:
                red += 1
            if r.get("total", 0) >= _FULL_MIN:
                full_runs += 1
                if (r.get("failed", 0) + r.get("errors", 0)) > 0:
                    full_red += 1
                    green_streak = 0
                else:
                    green_streak += 1
            last = r
    except OSError:
        pass
    _TESTS_CACHE.update(ts=time.time(),
                        stats={"runs": runs, "total": total,
                               "passed": passed, "failed": failed,
                               "red_runs": red, "last": last,
                               "full_runs": full_runs,
                               "full_red": full_red,
                               "green_streak": green_streak})
    return _TESTS_CACHE["stats"]
