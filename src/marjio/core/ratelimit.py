"""Basit kayan-pencere rate limiter — localhost API koruması.

Bellek-içi; süreç başına ayrı durum. Tek instance app.py middleware'inde
yaşar. Amacı kötüye kullanım/sInvoker koruması değil, sonsuz döngüde
çalışan istemcinin (tarayıcı refresh fırtınası, bozuk UI scripti)
backend'i boğmasını engellemek.
"""

from __future__ import annotations

import threading
import time
from collections import deque


class RateLimiter:
    """key başına (limit, window_s) kayan pencere sayacı."""

    def __init__(self, max_keys: int = 4096) -> None:
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._max_keys = max_keys

    def allow(self, key: str, limit: int,
              window_s: float = 60.0) -> tuple[bool, float]:
        """İstek kabul mü? (ok, retry_after_sn)."""
        now = time.monotonic()
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                if len(self._buckets) >= self._max_keys:
                    # Belleşimi şişirme: en eski eklenen çeyreği at
                    drop = max(1, self._max_keys // 4)
                    for k in list(self._buckets)[:drop]:
                        self._buckets.pop(k, None)
                dq = self._buckets[key] = deque()
            while dq and now - dq[0] >= window_s:
                dq.popleft()
            if len(dq) >= limit:
                retry = window_s - (now - dq[0])
                return False, max(retry, 0.1)
            dq.append(now)
            return True, 0.0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
