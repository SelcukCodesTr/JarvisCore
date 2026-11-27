"""PLAN-3.0 Faz 2.3 — kod düzenlemesi sonrası arka plan test koşusu.

write_file/edit_file başarılı olduğunda proje kökünde test altyapısı
varsa (pytest/unittest) testler arka planda koşar; sonuç
`data/last_tests.json`'a yazılır ve bir sonraki sohbet turunun
runtime_ctx'ine "son test: N geçti / M kaldı" notu olarak girer.
Sonuç bloklayıcı değildir — yalnızca bilgidir; model isterse
run_command ile kendisi de doğrulayabilir.

v1 kapsamı: Python/pytest. Node (package.json test scripti) ve diğer
yığınlar sonraki sürüm adayı.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
STORE = DATA / "last_tests.json"

_lock = threading.Lock()
_MAX_ROOTS = 50
_FRESH_SECONDS = 30 * 60      # context_note bu süre içinde gösterir
_MIN_INTERVAL = 90            # aynı kök için tekrar koşu aralığı
_TIMEOUT = 240                # pytest tavanı (saniye)

_PYTEST_MARKERS = ("pytest.ini", "tox.ini", "setup.cfg",
                   "pyproject.toml", "conftest.py")
_TEST_RES = (
    ("passed", re.compile(r"(\d+)\s+passed")),
    ("failed", re.compile(r"(\d+)\s+failed")),
    ("error", re.compile(r"(\d+)\s+errors?")),
    ("skipped", re.compile(r"(\d+)\s+skipped")),
)


def _load() -> dict[str, Any]:
    try:
        d = json.loads(STORE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d: dict[str, Any]) -> None:
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(STORE)
    except OSError:
        pass


def _key(root: Path) -> str:
    return str(root.resolve()).lower()


def has_tests(root: Path) -> bool:
    """Kök dizinde pytest/unittest izi var mı?"""
    try:
        if not root.is_dir():
            return False
        for m in _PYTEST_MARKERS:
            if (root / m).exists():
                return True
        tdir = root / "tests"
        if tdir.is_dir() and any(tdir.glob("test_*.py")):
            return True
        # Kökte veya bir alt dizinde test_*.py (sığ tarama)
        for p in root.glob("test_*.py"):
            return True
        for sub in root.iterdir():
            if sub.is_dir() and not sub.name.startswith((".", "__")):
                for p in sub.glob("test_*.py"):
                    return True
                for p in sub.glob("*_test.py"):
                    return True
    except OSError:
        return False
    return False


def detect_command(root: Path) -> list[str] | None:
    """Uygun test komutunu döner; test altyapısı yoksa None."""
    if not has_tests(root):
        return None
    return [sys.executable, "-m", "pytest", "-q", "--tb=short"]


def _summarize(rc: int, out: str) -> tuple[bool, str]:
    """pytest çıktısından (ok, kısa özet) üretir."""
    tail = "\n".join(out.strip().splitlines()[-3:])[:300]
    counts = {k: (int(m.group(1)) if (m := rx.search(out)) else 0)
              for k, rx in _TEST_RES}
    if counts["passed"] or counts["failed"] or counts["error"]:
        parts = [f"{counts['passed']} geçti"] if counts["passed"] else []
        if counts["failed"]:
            parts.append(f"{counts['failed']} kaldı")
        if counts["error"]:
            parts.append(f"{counts['error']} hata")
        if counts["skipped"]:
            parts.append(f"{counts['skipped']} atlandı")
        return rc == 0, ", ".join(parts) or tail
    return rc == 0, tail or f"çıkış kodu {rc}"


def maybe_schedule(root: str | Path, *, project_id: str | None = None,
                   min_interval: float = _MIN_INTERVAL) -> str | None:
    """Test koşusunu arka plana atar; iş kimliği veya None döner.

    pytest'in kendi içinden çağrılırsa (testler jarviscore'u
    import ederken dosya yazarsa) özyineleme olmasın diye reddeder.
    """
    if "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ:
        return None
    r = Path(root)
    cmd = detect_command(r)
    if cmd is None:
        return None
    k = _key(r)
    ts0 = time.time()
    with _lock:
        d = _load()
        prev = d.get(k) or {}
        if ts0 - float(prev.get("ts_start") or 0) < min_interval:
            return None
        d[k] = {**prev, "ts_start": ts0, "status": "running",
                "cmd": " ".join(cmd[-3:])}
        _save(d)

    def _run() -> str:
        try:
            p = subprocess.run(cmd, cwd=str(r), capture_output=True,
                               text=True, timeout=_TIMEOUT,
                               errors="replace")
            ok, summary = _summarize(p.returncode,
                                     (p.stdout or "") + "\n"
                                     + (p.stderr or ""))
        except subprocess.TimeoutExpired:
            ok, summary = False, f"zaman aşımı ({_TIMEOUT}sn)"
        except Exception as e:  # noqa: BLE001 — işçi sınırı
            ok, summary = False, str(e)[:200]
        with _lock:
            d = _load()
            d[k] = {"ts": time.time(), "ts_start": ts0,
                    "ok": ok, "summary": summary,
                    "cmd": " ".join(cmd[-3:]),
                    "project_id": project_id}
            # kök başına tek kayıt — en eskileri buda
            if len(d) > _MAX_ROOTS:
                for old in sorted(d, key=lambda x: d[x].get("ts", 0))[
                        :len(d) - _MAX_ROOTS]:
                    d.pop(old, None)
            _save(d)
        return summary

    from jarviscore.core import jobs  # noqa: PLC0415 — tembel
    return jobs.start("test", f"Otomatik test: {r.name}", _run)


def latest(root: str | Path) -> dict[str, Any] | None:
    return _load().get(_key(Path(root)))


def context_note(root: str | Path | None) -> str:
    """Son test koşusu taze ise runtime_ctx satırı; değilse ''."""
    if not root:
        return ""
    e = latest(root)
    if not e or not e.get("ts"):
        return ""
    age = time.time() - float(e["ts"])
    if age > _FRESH_SECONDS:
        return ""
    when = time.strftime("%H:%M", time.localtime(e["ts"]))
    ago = (f"{int(age // 60)} dk önce" if age >= 120
           else f"{int(age)} sn önce")
    icon = "✅" if e.get("ok") else "❌"
    return (f"Son otomatik test koşusu ({when}, {ago}): "
            f"{icon} {e.get('summary') or '?'} — `{e.get('cmd')}`. "
            "Güncel doğrulama için run_command ile tekrar koşturabilirsin.")
