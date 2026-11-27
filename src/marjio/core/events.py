"""İç olay veriyolu — değişiklik anında aboneye haber verir.

Periyodik yoklama yerine mutasyon noktalarından `publish()` çağrılır;
`/api/events` SSE ucu aboneye iletir. Abone yoksa publish bedavadır.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any

_subs: list[queue.Queue] = []
_lock = threading.Lock()


def publish(kind: str, data: dict[str, Any] | None = None) -> None:
    """Olay yayınla — abone yoksa no-op."""
    msg = json.dumps({"kind": kind, "ts": time.time(),
                      "data": data or {}}, ensure_ascii=False)
    with _lock:
        subs = list(_subs)
    for q in subs:
        try:
            q.put_nowait(msg)
        except queue.Full:
            pass


def subscribe() -> queue.Queue:
    q: queue.Queue = queue.Queue(maxsize=200)
    with _lock:
        _subs.append(q)
    return q


def unsubscribe(q: queue.Queue) -> None:
    with _lock:
        if q in _subs:
            _subs.remove(q)
