"""pytest hooking: her koşunun sonucunu data/test_history.jsonl'e yazar.

Jarvis persona'sı 'başarılı/başarısız test' istatistiğini buradan okur.
"""

import json
import sys
import time
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _no_os_toast(monkeypatch):
    """D3: gerçek Windows toast'u mock'la — her çağrı kapanana kadar
    bekliyordu (test suite'ini ~50 sn yavaşlatıyordu)."""
    try:
        from jarviscore.core import notify as _notify
    except ImportError:
        return
    monkeypatch.setattr(_notify, "toast", lambda *a, **k: True)


@pytest.fixture(autouse=True)
def _isolate_server_journal(tmp_path, monkeypatch):
    """Testler gerçek data/journal.jsonl'a yazmasın.

    ToolLayer ve Quarantine import anında gerçek journal nesnesine
    bağlanır; srv.journal'ı yamak tek başına yetmez — iç referanslar
    da tmp journal'a çevrilir. app modülü import edilmemişse no-op.
    """
    if "jarviscore.server.app" not in sys.modules:
        return
    import jarviscore.server.app as srv
    from jarviscore.core.journal import Journal
    j = Journal(tmp_path.parent / f"journal-{tmp_path.name}.jsonl")
    monkeypatch.setattr(srv, "journal", j)
    monkeypatch.setattr(srv.tools, "journal", j)
    monkeypatch.setattr(srv.quarantine, "journal", j)


@pytest.fixture(autouse=True)
def _restore_engine_mode():
    """C2: global PolicyEngine modu testler arası sızmasın — her test
    öncesi modu hatırla, sonra geri yükle."""
    if "jarviscore.server.app" not in sys.modules:
        yield
        return
    import jarviscore.server.app as srv
    old = srv.engine.mode
    yield
    try:
        srv.engine.set_mode(old)
    except Exception:
        pass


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


@pytest.fixture(autouse=True)
def _isolate_pending_approvals(tmp_path, monkeypatch):
    """Bekleyen onaylar testler arası ve diske sızmasın.

    _pending_save gerçek data/pending_approvals.json'a yazıyordu;
    art arda test koşularında 30 dk TTL'li kayıtlar birikip
    /api/chat'i 'onay bekliyor' yanıtına kilitliyordu (v2.2.4)."""
    if "jarviscore.server.app" not in sys.modules:
        yield
        return
    import jarviscore.server.app as srv
    monkeypatch.setattr(srv, "_PENDING_FILE",
                        tmp_path / "pending_approvals.json")
    try:
        with srv._PENDING_LOCK:
            srv._pending_tools.clear()
    except Exception:
        pass
    yield
