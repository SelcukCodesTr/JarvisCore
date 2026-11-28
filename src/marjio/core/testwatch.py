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
import shutil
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
_FAILED_RE = re.compile(r"^FAILED\s+(\S+)", re.M)
_ERR_RE = re.compile(r"No module named ['\"]pytest['\"]")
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


def _has_npm_test(root: Path) -> str | None:
    """package.json'da test scripti varsa npm binary yolunu döner."""
    try:
        pkg = root / "package.json"
        if not pkg.is_file():
            return None
        scripts = (json.loads(pkg.read_text(encoding="utf-8"))
                   .get("scripts") or {})
        if "test" not in scripts:
            return None
        return shutil.which("npm") or shutil.which("npm.cmd")
    except Exception:
        return None


def detect_command(root: Path) -> list[str] | None:
    """Uygun test komutunu döner; test altyapısı yoksa None.

    Öncelik: Python/pytest (unittest fallback koşuda devreye girer),
    sonra Node `npm test`."""
    if not has_tests(root):
        npm = _has_npm_test(root)
        if npm:
            return [npm, "test"]
        return None
    return [sys.executable, "-m", "pytest", "-q", "--tb=short"]


def _unittest_fallback(root: Path) -> list[str]:
    """pytest kurulu değilse unittest discover dene (tests/ varsa)."""
    tdir = root / "tests"
    start = "tests" if tdir.is_dir() else "."
    return [sys.executable, "-m", "unittest", "discover",
            "-s", start, "-p", "test_*.py", "-q"]


def _run_cmd(cmd: list[str], cwd: Path) -> tuple[int, str]:
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True,
                       text=True, timeout=_TIMEOUT, errors="replace")
    return p.returncode, (p.stdout or "") + "\n" + (p.stderr or "")


def _summarize(rc: int, out: str) -> tuple[bool, str]:
    """pytest/unittest çıktısından (ok, kısa özet) üretir.

    Başarısızlıkta ilk FAILED satırını özete ekler — model bir
    sonraki turda "neyi düzeltmeliyim"i bağlamdan okuyabilir."""
    tail = "\n".join(out.strip().splitlines()[-3:])[:300]
    counts = {k: (int(m.group(1)) if (m := rx.search(out)) else 0)
              for k, rx in _TEST_RES}
    fail = ""
    fm = _FAILED_RE.search(out)
    if fm:
        fail = f" — ilk hata: {fm.group(1)[:120]}"
    if counts["passed"] or counts["failed"] or counts["error"]:
        parts = [f"{counts['passed']} geçti"] if counts["passed"] else []
        if counts["failed"]:
            parts.append(f"{counts['failed']} kaldı")
        if counts["error"]:
            parts.append(f"{counts['error']} hata")
        if counts["skipped"]:
            parts.append(f"{counts['skipped']} atlandı")
        return rc == 0, (", ".join(parts) or tail) + fail
    # unittest çıktısı: "FAILED (failures=2)" / "OK"
    if "FAILED" in out or "ERROR" in out:
        um = re.search(r"FAILED \(([^)]*)\)", out)
        return False, (um.group(0)[:120] if um else tail) + fail
    if re.search(r"^OK\b", out, re.M):
        return True, "unittest OK" + fail
    return rc == 0, tail or f"çıkış kodu {rc}"


def _suspects(root: Path, since_ts: float) -> list[str]:
    """Kök altında `since_ts`'den beri değişen dosyalar (en yeni önce,
    tekil, en fazla 8) — test-kırma korelasyonu: journal'daki
    file_change kayıtlarından şüpheli listesini üretir."""
    try:
        from marjio.server import app as _srv  # noqa: PLC0415
        j = getattr(_srv, "journal", None)
        if j is None:
            return []
        base = str(root.resolve()).lower()
        prefix = base + os.sep
        out: list[str] = []
        seen: set[str] = set()
        for e in reversed(j.tail(2000, since=since_ts or None)):
            if e.get("kind") != "file_change":
                continue
            p = str((e.get("data") or {}).get("path") or "")
            if not p:
                continue
            try:
                rp = str(Path(p).resolve()).lower()
            except OSError:
                continue
            if rp != base and not rp.startswith(prefix):
                continue
            rel = os.path.relpath(p, root)
            if rel not in seen:
                seen.add(rel)
                out.append(rel)
            if len(out) >= 8:
                break
        return out
    except Exception:  # noqa: BLE001 — korelasyon opsiyonel
        return []


def maybe_schedule(root: str | Path, *, project_id: str | None = None,
                   min_interval: float = _MIN_INTERVAL) -> str | None:
    """Test koşusunu arka plana atar; iş kimliği veya None döner.

    pytest'in kendi içinden çağrılırsa (testler marjio'u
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
        used_cmd = cmd
        try:
            rc, out = _run_cmd(cmd, r)
            # pytest kurulu değilse unittest discover'a düş
            if rc != 0 and _ERR_RE.search(out):
                used_cmd = _unittest_fallback(r)
                rc, out = _run_cmd(used_cmd, r)
            ok, summary = _summarize(rc, out)
        except subprocess.TimeoutExpired:
            ok, summary = False, f"zaman aşımı ({_TIMEOUT}sn)"
        except Exception as e:  # noqa: BLE001 — işçi sınırı
            ok, summary = False, str(e)[:200]
        # Test-kırma korelasyonu: kırmızıdaysa son yeşil koşudan (yoksa
        # önceki koşudan) beri kök altında değişen dosyaları şüpheli
        # olarak kaydet — onarım turu ve context_note kullanır.
        prev_rec = _load().get(k) or {}
        _lg = float(prev_rec.get("last_green_ts") or 0)
        suspects = ([] if ok else _suspects(
            r, _lg or float(prev_rec.get("ts") or ts0)))
        with _lock:
            d = _load()
            rec = {"ts": time.time(), "ts_start": ts0,
                   "ok": ok, "summary": summary,
                   "cmd": " ".join(used_cmd[-3:]),
                   "project_id": project_id}
            if ok:
                rec["last_green_ts"] = time.time()
            else:
                if _lg:
                    rec["last_green_ts"] = _lg
                if suspects:
                    rec["suspects"] = suspects
            d[k] = rec
            # kök başına tek kayıt — en eskileri buda
            if len(d) > _MAX_ROOTS:
                for old in sorted(d, key=lambda x: d[x].get("ts", 0))[
                        :len(d) - _MAX_ROOTS]:
                    d.pop(old, None)
            _save(d)
        # Karakter XP — yeşil koşu ödül, kırmızı form kaybettirir.
        try:
            from marjio.core import character as _ch  # noqa: PLC0415
            _ch.award("test_green" if ok else "test_red",
                      40 if ok else 0,
                      label=f"test {'yeşil' if ok else 'kırmızı'}: "
                            f"{r.name}",
                      form_delta=0 if ok else -15)
        except Exception:  # noqa: BLE001 — karakter opsiyonel
            pass
        # DoD onarım döngüsü — kırmızıda sınırlı otomatik onarım turu
        # (Çırak+ seviye kapılı, devre kesicili); yeşilde sayaç sıfırlanır.
        try:
            from marjio.core import dod as _dod  # noqa: PLC0415
            if ok:
                _dod.note_green(r)
            else:
                _dod.maybe_repair(r, project_id=project_id,
                                  summary=summary)
        except Exception:  # noqa: BLE001 — DoD opsiyonel
            pass
        return summary

    from marjio.core import jobs  # noqa: PLC0415 — tembel
    return jobs.start("test", f"Otomatik test: {r.name}", _run)


def latest(root: str | Path) -> dict[str, Any] | None:
    return _load().get(_key(Path(root)))


def last_all(limit: int = 20) -> list[dict[str, Any]]:
    """Tüm köklerin en son test koşuları (yeniden eskiye)."""
    d = _load()
    items = [dict(v, root=k) for k, v in d.items() if v.get("ts")]
    items.sort(key=lambda x: x.get("ts", 0), reverse=True)
    return items[:limit]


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
    note = (f"Son otomatik test koşusu ({when}, {ago}): "
            f"{icon} {e.get('summary') or '?'} — `{e.get('cmd')}`.")
    susp = e.get("suspects") or []
    if susp:
        note += (" Şüpheli dosyalar (son yeşilden beri değişen): "
                 + ", ".join(str(s) for s in susp[:5]) + ".")
    return (note + " Güncel doğrulama için run_command ile tekrar "
            "koşturabilirsin.")
