"""İşlem günlüğü: eklemeli (append-only) JSONL denetim kaydı.

Her politika kararı, dosya değişikliği, onay ve model işlemi buraya
yazılır. Kayıtlar silinmez; düzeltme yeni kayıtla yapılır.
"""

from __future__ import annotations

import contextvars
import json
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterator

# Aktif proje kapsamı — chat turu project_id ile açıldığında aynı
# thread'deki tüm journal.append çağrılarına data.project_id enjekte
# edilir (proje sağlık skoru/pulse/sıcak dosya bunları sayar).
ACTIVE_PROJECT: contextvars.ContextVar = contextvars.ContextVar(
    "marjio_active_project", default=None)


@contextmanager
def project_scope(project_id: str | None):
    tok = ACTIVE_PROJECT.set(project_id)
    try:
        yield
    finally:
        ACTIVE_PROJECT.reset(tok)


@dataclass
class JournalEntry:
    ts: float
    kind: str                       # policy_decision | file_change | approval | model | chat | system
    actor: str = "marjio"
    summary: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    entry_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Journal:
    """Tek dosyalık, thread-safe, eklemeli günlük."""

    def __init__(self, path: Path | str, *, max_bytes: int = 8 * 1024 * 1024,
                 keep: int = 3) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._max_bytes = max_bytes
        self._keep = keep
        if not self.path.exists():
            self.path.touch()

    def append(self, kind: str, summary: str = "", *,
               actor: str = "marjio", data: dict[str, Any] | None = None) -> JournalEntry:
        from marjio.core.redact import mask, mask_obj
        d = dict(data or {})
        pid = ACTIVE_PROJECT.get()
        if pid and "project_id" not in d:
            d["project_id"] = pid
        entry = JournalEntry(ts=time.time(), kind=kind, actor=actor,
                             summary=mask(summary),
                             data=mask_obj(d))
        line = json.dumps(entry.to_dict(), ensure_ascii=False)
        with self._lock:
            from marjio.core.rotate import rotate_if_big
            rotate_if_big(self.path, self._max_bytes, self._keep)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        try:
            from marjio.core import events as _ev
            _ev.publish("journal", {"kind": kind})
        except Exception:
            pass
        return entry

    def tail(self, n: int = 100, *,
             since: float | None = None) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        try:
            with self.path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            e = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if since is not None and \
                                float(e.get("ts") or 0) < since:
                            continue
                        entries.append(e)
        except OSError:
            return []
        return entries[-n:]

    def prune_older_than(self, days: float) -> int:
        """`days` günden eski kayıtları aktif dosya + rotasyonlardan
        siler (system.journal_keep_days — gece bakımında çağrılır).
        Bozuk satırlar korunur; yeniden yazım tmp+replace ile atomik.
        Dönen: silinen kayıt sayısı."""
        cutoff = time.time() - float(days) * 86400
        from marjio.core.rotate import rotated_paths
        removed = 0
        with self._lock:
            for p in [*rotated_paths(self.path, self._keep), self.path]:
                try:
                    lines = p.read_text(encoding="utf-8").splitlines()
                except OSError:
                    continue
                kept: list[str] = []
                changed = False
                for line in lines:
                    s = line.strip()
                    if not s:
                        continue
                    try:
                        e = json.loads(s)
                        old = float(e.get("ts") or 0) < cutoff
                    except (json.JSONDecodeError, TypeError,
                            ValueError):
                        old = False          # bozuk satırı koru
                    if old:
                        removed += 1
                        changed = True
                    else:
                        kept.append(s)
                if changed:
                    tmp = p.with_name(p.name + ".tmp")
                    tmp.write_text(
                        "\n".join(kept) + ("\n" if kept else ""),
                        encoding="utf-8")
                    tmp.replace(p)
        return removed

    def iter_all(self) -> Iterator[dict[str, Any]]:
        """Aktif dosya + rotasyonlu kopyaları (eskiden yeniye) gezer."""
        from marjio.core.rotate import rotated_paths
        paths = [*rotated_paths(self.path, self._keep), self.path]
        for p in paths:
            try:
                f = p.open("r", encoding="utf-8")
            except OSError:
                continue
            with f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        continue
