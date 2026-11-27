"""Yönlendirme (redirect) güvenliği — S29/F1.

Politika kararı yalnızca kullanıcının verdiği ilk URL için alınır;
`urllib` ve tarayıcı varsayılan olarak `Location` zincirini otomatik
izler. Bu, finans engelini (değiştirilemez kural) ve SSRF korumasını
atlamak için kullanılabilir. Bu modül her yönlendirme hedefini yeniden
politikadan geçiren opener üretir.
"""
from __future__ import annotations

import urllib.request
from typing import Any

from .engine import PolicyEngine
from .model import Action, ActionType


class PolicyRedirectError(RuntimeError):
    """Bir yönlendirme hedefi politika tarafından reddedildi."""

    def __init__(self, reason: str, url: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.url = url


def guarded_opener(engine: PolicyEngine, *, approved: bool = False,
                   handlers: tuple[Any, ...] = ()) -> urllib.request.OpenerDirector:
    """Politika-kontrollü yönlendirme yapan `OpenerDirector` döner.

    `handlers` verilirse (örn. HTTPSHandler) aynı opener'a eklenir.
    Harici bir HTTPRedirectHandler varsa varsayılanRedirectHandler
    zaten build_opener tarafından atlanır; yine de garanti için kendi
    sınıfımızı kullanırız.
    """
    class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            decision = engine.evaluate(Action(
                type=ActionType.NETWORK_READ, url=newurl, approved=approved))
            if not decision.allowed:
                raise PolicyRedirectError(
                    decision.reason or "yönlendirme politika tarafından engellendi",
                    newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    return urllib.request.build_opener(*handlers, _CheckedRedirect)
