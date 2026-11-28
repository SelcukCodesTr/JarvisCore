"""Canlı işlem durumları — app.py'den çıkarıldı (C9).

`/api/activity` yoklaması ve `_activity_done` ile temizlenen kısa
ömürlü ilerleme göstergeleri. Tamamen bellek-içi; kalıcı değil.
app.py `from .activity import ...` ile yeniden dışa aktarır —
`_srv._activity` çağrı-anı çözümü korunur.
"""
from __future__ import annotations

import threading
import time

_ACTIVITIES: dict[str, dict] = {}
_ACTIVITY_LOCK = threading.Lock()


def _activity(key: str, text: str) -> None:
    with _ACTIVITY_LOCK:
        _ACTIVITIES[key] = {"text": text, "ts": time.time()}


def _activity_done(key: str) -> None:
    with _ACTIVITY_LOCK:
        _ACTIVITIES.pop(key, None)
