"""Sunucu taraflı onay jetonları — S30/F2.

`approved=true` artık istemcinin kendi kendine verebileceği bir bayrak
değil: yalnızca `/api/tools/approve` (admin kapsamı) tarafından, tam
aynı çağrının parmak izi için üretilmiş, tek kullanımlık ve kısa
ömürlü bir jetonla birlikte gönderilirse kabul edilir.

Bu sayede `write` scope sahibi bir API istemcisi onay kapılarını
atlayamaz; onay kararı her zaman kullanıcı etkileşimini temsil eden
ayrı bir isteğin sonucudur.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time

_TTL_S = 5 * 60
_LOCK = threading.Lock()
_TOKENS: dict[str, tuple[str, float]] = {}


def fingerprint(payload: dict) -> str:
    """Çağrının kanonik parmak izi — jeton başka bir çağrıda kullanılamaz."""
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                     default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue(payload: dict) -> str:
    token = secrets.token_urlsafe(24)
    with _LOCK:
        now = time.time()
        for key, (_, ts) in list(_TOKENS.items()):
            if now - ts > _TTL_S:
                _TOKENS.pop(key, None)
        _TOKENS[token] = (fingerprint(payload), now)
    return token


def consume(token: str | None, payload: dict) -> bool:
    """Jetonu doğrular ve tek kullanımlık olarak tüketir."""
    if not token:
        return False
    with _LOCK:
        item = _TOKENS.pop(token, None)
        if item is None:
            return False
        fp, ts = item
        return fp == fingerprint(payload) and time.time() - ts <= _TTL_S
