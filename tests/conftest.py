"""pytest hooking: her koşunun sonucunu data/test_history.jsonl'e yazar.

Jarvis persona'sı 'başarılı/başarısız test' istatistiğini buradan okur.
"""

import json
import time
from pathlib import Path


def pytest_sessionfinish(session, exitstatus):
    try:
        stats = session.config.pluginmanager.getplugin("terminalreporter")
        if stats is None:
            return
        rep = stats.stats
        passed = len(rep.get("passed", []))
        failed = (len(rep.get("failed", [])) + len(rep.get("error", []))
                  + len(rep.get("errors", [])))
        skipped = len(rep.get("skipped", []))
        total = passed + failed + skipped
        hist = Path(__file__).resolve().parents[1] / "data" / "test_history.jsonl"
        hist.parent.mkdir(parents=True, exist_ok=True)
        with hist.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": time.time(), "total": total, "passed": passed,
                "failed": failed, "skipped": skipped,
                "exitstatus": int(exitstatus),
            }, ensure_ascii=False) + "\n")
    except Exception:
        pass  # kayıt hatası testi asla bozmamalı
