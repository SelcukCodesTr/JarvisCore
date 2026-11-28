"""Niyet algılama, web araştırması ve hafıza konsolidasyonu endpoint'leri.

Faz C3: app.py içindeki son satır içi endpoint'ler buraya taşındı.
"""
from __future__ import annotations

import hashlib
import json
import re
import ssl
import time
import urllib.parse
import urllib.request
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response

from marjio.core import intent as _intent
from marjio.core import websearch as _websearch
from marjio.core.memory_consolidation import (
    MemoryConsolidator, default_embed_fn)
from marjio.policy.model import Action, ActionType

router = APIRouter()

# M10: favicon / link önizleme disk önbelleği
def __getattr__(name: str):
    """FAVICON_DIR tembel çözülür — _srv import'u
    dosya sonunda (C16 import-sırası düzeltmesi)."""
    if name == "FAVICON_DIR":
        d = _srv.DATA / "favicons"
        d.mkdir(parents=True, exist_ok=True)
        globals()["FAVICON_DIR"] = d
        return d
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}")
_FAV_TTL = 30 * 86400        # 30 gün başarılı önbellek
_MISS_TTL = 3 * 86400        # 3 gün başarısız deneme
_MAX_IMG = 512 * 1024


def _gate_url(url: str) -> None:
    """Ağ okuması politika motorundan + SSRF korumasından geçmeli."""
    from marjio.policy.ssrf import check_url_public, SSRFError
    try:
        check_url_public(url)
    except SSRFError as e:
        raise HTTPException(403, str(e)) from e
    d = _srv.engine.evaluate(Action(type=ActionType.NETWORK_READ, url=url))
    if not d.allowed:
        raise HTTPException(403, d.reason or "ağ erişimi politika tarafından engellendi")


def _cache_path(key: str, ext: str) -> Path:
    return FAVICON_DIR / f"{key}.{ext}"


_MIME_BY_EXT = {".png": "image/png", ".jpg": "image/jpeg",
                ".gif": "image/gif", ".webp": "image/webp",
                ".svg": "image/svg+xml", "": "application/octet-stream"}


def _download(url: str, timeout: int = 8) -> tuple[bytes, str]:
    _gate_url(url)
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:  # pragma: no cover - certifi genelde kurulu
        ctx = ssl.create_default_context()
    req = urllib.request.Request(
        url, headers={"User-Agent": "Marjio/2.0 (favicon)"})
    # S29/F1 — favicon/og:image yönlendirmelerinde de finans engeli ve
    # SSRF koruması yeniden uygulanır.
    from marjio.policy.redirect import (
        PolicyRedirectError, guarded_opener)
    opener = guarded_opener(
        _srv.engine, handlers=(urllib.request.HTTPSHandler(context=ctx),))
    try:
        with opener.open(req, timeout=timeout) as r:
            ctype = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
            raw = r.read(_MAX_IMG)
    except PolicyRedirectError as exc:
        raise HTTPException(403, str(exc)) from exc
    return raw, ctype


def _sniff(raw: bytes, ctype: str = "") -> str:
    if raw.startswith(b"\x89PNG"):
        return "image/png"
    if raw.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if raw.startswith(b"GIF8"):
        return "image/gif"
    if raw.startswith(b"RIFF") and b"WEBP" in raw[:16]:
        return "image/webp"
    if raw.lstrip().startswith(b"<svg") or b"<svg" in raw[:400]:
        return "image/svg+xml"
    if ctype.startswith("image/"):
        return ctype
    if raw.startswith(b"<") or ctype in ("text/html", "text/plain"):
        raise ValueError("görsel değil")
    return "application/octet-stream"


def _cached_fetch(key: str, urls: list[str]) -> tuple[bytes, str]:
    """Disk önbelleğinden döner; yoksa sırayla URL dener."""
    stamp = _cache_path(key, "stamp")
    hit = next(iter(sorted(FAVICON_DIR.glob(key + ".img*"))), None)
    if hit and time.time() - hit.stat().st_mtime < _FAV_TTL:
        ext = hit.suffix if hit.suffix in _MIME_BY_EXT else ""
        return hit.read_bytes(), _MIME_BY_EXT[ext]
    if stamp.exists() and time.time() - stamp.stat().st_mtime < _MISS_TTL:
        raise HTTPException(404, "favicon önbellekte yok")
    last: Exception | None = None
    for u in urls:
        try:
            raw, ctype = _download(u)
            mime = _sniff(raw, ctype)
            ext = {"image/png": ".png", "image/jpeg": ".jpg",
                   "image/gif": ".gif", "image/webp": ".webp",
                   "image/svg+xml": ".svg"}.get(mime, "")
            p = _cache_path(key, "img" + ext)
            p.write_bytes(raw)
            stamp.write_text(str(time.time()))
            return raw, mime
        except HTTPException:
            raise
        except Exception as e:  # ağ hatası → sonraki aday
            last = e
    stamp.write_text(str(0))
    raise HTTPException(404, f"favicon bulunamadı: {last or '?'}")


@router.get("/api/favicon")
def api_favicon(url: str, raw: int = 0):
    """Site favicon'u veya `raw=1` ile doğrudan görsel URL'si (proxy).

    Google s2 → site /favicon.ico sırasıyla denenir; sonuç diskte
    `data/favicons/` altında tutulur.
    """
    u = (url or "").strip()
    if not u.lower().startswith(("http://", "https://")):
        raise HTTPException(400, "Yalnızca http/https")
    key = hashlib.sha1(u.encode("utf-8", "replace")).hexdigest()[:24]
    if raw:
        data, mime = _cached_fetch(key, [u])
    else:
        host = urllib.parse.urlsplit(u).hostname or ""
        if not host:
            raise HTTPException(400, "Geçersiz URL")
        data, mime = _cached_fetch(key, [
            "https://www.google.com/s2/favicons?sz=64&domain="
            + urllib.parse.quote(host),
            f"https://{host}/favicon.ico",
        ])
    # Yabancı SVG/HTML içeriği aynı origin'de script çalıştırmasın.
    return Response(content=data, media_type=mime,
                    headers={"Cache-Control": "public, max-age=86400",
                             "X-Content-Type-Options": "nosniff",
                             "X-Frame-Options": "DENY",
                             "Content-Security-Policy": "sandbox; default-src 'none'"})


_FRAMEABLE_CACHE: dict[str, tuple[float, bool, str]] = {}
_FRAMEABLE_TTL = 3600


@router.get("/api/frameable")
def api_frameable(url: str):
    """URL'nin sidebar iframe'inde açılıp açılmayacağını döndürür.

    X-Frame-Options: DENY/SAMEORIGIN veya CSP frame-ancestors kısıtı
    olan siteler (YouTube vb.) iframe'de boş görünür — bunlar harici
    tarayıcıya yönlendirilir. HEAD dener, desteklemeyen sunucuda GET'e
    düşer; sonuç 1 saat önbelleklenir.
    """
    u = (url or "").strip()
    if not u.lower().startswith(("http://", "https://")):
        raise HTTPException(400, "Yalnızca http/https")
    now = time.time()
    hit = _FRAMEABLE_CACHE.get(u)
    if hit and now - hit[0] < _FRAMEABLE_TTL:
        return {"frameable": hit[1], "reason": hit[2]}
    _gate_url(u)
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:  # pragma: no cover
        ctx = ssl.create_default_context()
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx))
    headers = {}
    try:
        req = urllib.request.Request(
            u, method="HEAD",
            headers={"User-Agent": "Marjio/2.0"})
        with opener.open(req, timeout=6) as r:
            headers = dict(r.headers.items())
    except Exception:
        try:
            req = urllib.request.Request(
                u, headers={"User-Agent": "Marjio/2.0"})
            with opener.open(req, timeout=6) as r:
                headers = dict(r.headers.items())
                r.close()
        except Exception:
            headers = {}
    low = {k.lower(): v for k, v in headers.items()}
    xfo = low.get("x-frame-options", "").upper()
    csp = low.get("content-security-policy", "")
    blocked = ""
    if "DENY" in xfo:
        blocked = "x-frame-options: deny"
    elif "SAMEORIGIN" in xfo:
        blocked = "x-frame-options: sameorigin"
    else:
        m = re.search(r"frame-ancestors\s+([^;]+)", csp, re.I)
        if m and "*" not in m.group(1):
            blocked = "csp frame-ancestors"
    ok = not blocked
    _FRAMEABLE_CACHE[u] = (now, ok, blocked or "ok")
    return {"frameable": ok, "reason": blocked or "ok"}


@router.get("/api/linkpreview")
def api_linkpreview(url: str):
    """og:image/twitter:image + başlık önizlemesi (önbellekli)."""
    u = (url or "").strip()
    if not u.lower().startswith(("http://", "https://")):
        raise HTTPException(400, "Yalnızca http/https")
    key = hashlib.sha1(("lp:" + u).encode("utf-8", "replace")).hexdigest()[:24]
    meta_p = _cache_path(key, "json")
    if meta_p.exists() and time.time() - meta_p.stat().st_mtime < _FAV_TTL:
        return json.loads(meta_p.read_text(encoding="utf-8"))
    try:
        raw, ctype = _download(u, timeout=8)
        html = raw.decode("utf-8", errors="replace")
    except HTTPException:
        raise
    except Exception:
        html = ""
    og = re.search(
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
        html, re.I)
    if not og:
        og = re.search(
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image',
            html, re.I)
    if not og:
        og = re.search(
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)',
            html, re.I)
    tm = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    img = urllib.parse.urljoin(u, og.group(1)) if og else ""
    title = re.sub(r"\s+", " ", tm.group(1)).strip()[:200] if tm else ""
    out = {"url": u, "title": title, "og_image": img}
    meta_p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


@router.post("/api/intent")
def api_intent(body: dict):
    """Niyet algılama — orkestratör/ajan modelleri için."""
    text = body.get("text", "")
    intent = _intent.classify(text)
    return {"intent": intent, "norm": _intent._norm(text),
            "continue": _intent.resolve_intent(
                text, body.get("last_intent"), body.get("last_topic"))}


@router.post("/api/websearch")
def api_websearch(body: dict):
    query = body.get("query", "").strip()
    results = _websearch.websearch.search(query, limit=int(body.get("limit", 5)))
    return {"query": query, "results": results}


@router.post("/api/webfetch")
def api_webfetch(body: dict):
    url = body.get("url", "")
    # Politika kapısı: finans engeli + mod + onay (require_approval_fetch).
    # Eskiden websearch.fetch_url doğrudan çağrılıyordu — kapı bypass'ı.
    d = _srv.engine.evaluate(Action(
        type=ActionType.NETWORK_READ, url=url,
        approved=bool(body.get("approved"))))
    if not d.allowed:
        if d.requires_approval:
            raise HTTPException(409, d.reason or "Onay gerekli")
        raise HTTPException(403, d.reason or "ağ erişimi engellendi")
    out = _websearch.websearch.fetch_url(url)
    _srv.journal.append("web", f"[webfetch] {url} — {out.get('title', '?')[:80]}",
                        data={"url": url, "title": out.get("title", ""),
                              "text_len": len(out.get("text", ""))})
    return out


@router.get("/api/websearch/config")
def api_websearch_config():
    return _websearch.WebSearchEngine.get_config()


@router.post("/api/websearch/config")
def api_websearch_config_set(body: dict):
    ok = _websearch.websearch.set_config(body.get("key", ""),
                                         body.get("value"))
    return {"ok": ok, "config": _websearch.WebSearchEngine.get_config()}


@router.post("/api/memory/consolidate")
def api_memory_consolidate():
    # Embedding servisi yoksa default_embed_fn None döner; pruning çalışır.
    consolidator = MemoryConsolidator(_srv.memory)
    stats = consolidator.consolidate(embed_fn=default_embed_fn(), journal=True)
    _srv.journal.append("memory", "[hafiza-konsolidasi]", data=stats)
    return stats

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
