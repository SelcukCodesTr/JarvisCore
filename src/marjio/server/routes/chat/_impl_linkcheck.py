"""Sohbet linkleri için canlılık yoklama — /api/linkcheck.

UI'da ölü link rozeti için üç durum: ok=true (yaşıyor),
ok=false (kesin ölü: 4xx/5xx/conn refused), ok=null (belirsiz:
timeout vb. — rozet basılmaz). 5dk cache.

SSRF koruması: LAN/iç ağ hedefleri ve private/loopback/link-local
IP'lere çözülen hostlar engellenir; yönlendirmeler de aynı kontrolden
geçer. router, _impl.router'a route-extend ile bağlanır.

Test uyumluluğu: `_linkcheck_open` çağrısı `_impl` üzerinden yapılır —
`monkeypatch.setattr(_impl, "_linkcheck_open", ...)` çalışmaya devam
eder; `_LINKCHECK_CACHE` nesnesi iki modülde ortaktır.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request

from fastapi import APIRouter

from marjio.server import app as _srv

router = APIRouter()

_LINKCHECK_CACHE: dict[str, tuple[float, bool | None]] = {}
_LINKCHECK_TTL = 300.0


def _linkcheck_blocked_host(url: str) -> bool:
    """LAN/iç ağ hedeflerini engelle (SSRF koruması)."""
    try:
        from urllib.parse import urlparse
        import ipaddress
        host = (urlparse(url).hostname or "").lower()
        if host in ("localhost", "localhost.localdomain") or \
                host.endswith(".local") or host.endswith(".internal"):
            return True
        try:
            ip = ipaddress.ip_address(host)
            return ip.is_private or ip.is_loopback or ip.is_link_local
        except ValueError:
            # S40/F12 — domain'i çözmeden geçmek iç ağ yoklamasına açık;
            # localhost'a/private IP'ye çözülen hostları da engelle.
            import socket
            try:
                for info in socket.getaddrinfo(host, None):
                    ip = ipaddress.ip_address(info[4][0])
                    if ip.is_private or ip.is_loopback or ip.is_link_local \
                            or ip.is_reserved or ip.is_multicast:
                        return True
            except (OSError, ValueError):
                return True   # çözülemeyen host — güvenli tarafta kal
            return False
    except Exception:
        return True


class _LinkcheckRedirect(urllib.request.HTTPRedirectHandler):
    """S40 — yönlendirme hedeflerini de aynı SSRF/politika kontrolünden geçir."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _linkcheck_blocked_host(newurl):
            raise urllib.error.URLError("iç adrese yönlendirme engellendi")
        try:
            d = _srv.engine.evaluate(_srv.Action(
                type=_srv.ActionType.NETWORK_READ, url=newurl))
            if not d.allowed:
                raise urllib.error.URLError(d.reason or "yönlendirme engellendi")
        except NameError:
            pass
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _linkcheck_open(req, timeout: int = 6):
    """Testlerin ve politikanın ortak ağ geçidi (S40)."""
    return urllib.request.build_opener(
        _LinkcheckRedirect).open(req, timeout=timeout)


@router.get("/api/linkcheck")
def linkcheck(url: str = ""):
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")) or len(url) > 2000:
        return {"ok": None, "reason": "geçersiz url"}
    if _linkcheck_blocked_host(url):
        return {"ok": None, "reason": "iç adres"}
    now = time.time()
    hit = _LINKCHECK_CACHE.get(url)
    if hit and now - hit[0] < _LINKCHECK_TTL:
        return {"ok": hit[1], "cached": True}
    ua = {"User-Agent": "Marjio-LinkCheck/1.0"}
    status: int | None = None
    try:
        # _impl üzerinden çağır — testler _impl._linkcheck_open'u
        # patch'ler (rebound güvenli).
        from . import _impl as _i  # noqa: PLC0415
        open_fn = getattr(_i, "_linkcheck_open", _linkcheck_open)
        req = urllib.request.Request(url, method="HEAD", headers=ua)
        try:
            with open_fn(req, timeout=6) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code
            if e.code in (403, 405, 501):   # HEAD'i reddeden siteler
                try:
                    req = urllib.request.Request(url, headers=ua)
                    with open_fn(req, timeout=6) as r:
                        status = r.status
                except urllib.error.HTTPError as e2:
                    status = e2.code
        except Exception:
            status = None   # timeout/bağlantı — belirsiz
    except Exception:
        status = None
    if status is None:
        ok = None                      # belirsiz — rozet basma
    else:
        ok = status < 400
    _LINKCHECK_CACHE[url] = (now, ok)
    if len(_LINKCHECK_CACHE) > 500:
        for k in list(_LINKCHECK_CACHE)[:100]:
            _LINKCHECK_CACHE.pop(k, None)
    return {"ok": ok, "status": status}
