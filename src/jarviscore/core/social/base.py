"""Platform adaptör sözleşmesi — her sosyal ağ bunu uygular."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

GRAPH_VER = "v21.0"
YT_UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
YT_API = "https://www.googleapis.com/youtube/v3"
TT_API = "https://open.tiktokapis.com/v2"
IG_API = f"https://graph.facebook.com/{GRAPH_VER}"

_UA = "JarvisCore/1.0 (+local agent)"


@dataclass
class PostContent:
    """Platformdan bağımsız içerik paketi."""

    text: str = ""                       # caption / açıklama / başlık
    media_paths: list[str] = field(      # yerel medya dosyaları
        default_factory=list)
    media_urls: list[str] = field(       # hazır public URL'ler
        default_factory=list)
    title: str = ""                      # YouTube başlığı gibi
    tags: list[str] = field(default_factory=list)
    kind: str = "post"                   # post | reel | story | short | video


@dataclass
class PostResult:
    ok: bool
    platform: str
    post_id: str = ""
    url: str = ""
    error: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "platform": self.platform,
                "post_id": self.post_id, "url": self.url,
                "error": self.error}


class SocialAdapter:
    """Tek platformun yayın arayüzü."""

    platform: str = ""

    def __init__(self, store) -> None:
        self.store = store

    # -- durum ------------------------------------------------------------

    def account(self) -> dict[str, Any]:
        return self.store.get(self.platform) or {}

    def configured(self) -> bool:
        return self.store.configured(self.platform)

    def status(self) -> dict[str, Any]:
        acc = self.account()
        return {"platform": self.platform,
                "configured": self.configured(),
                "account": self.store.public_view().get(self.platform, {}),
                "limits": self.limits()}

    def limits(self) -> dict[str, Any]:
        return {}

    # -- yayın ------------------------------------------------------------

    def post(self, content: PostContent) -> PostResult:
        raise NotImplementedError

    # -- doğrulama ----------------------------------------------------------

    def verify(self) -> tuple[bool, str]:
        """Kimlik bilgisinin gerçekten çalıştığını sınar.
        (ok, kullanıcıya gösterilecek detay) döner."""
        if self.configured():
            return True, "hesap bağlı"
        return False, "hesap bağlı değil"

    # -- HTTP -------------------------------------------------------------

    @staticmethod
    def _req(url: str, *, method: str = "GET", data: bytes | None = None,
             headers: dict[str, str] | None = None,
             timeout: float = 60.0,
             form: dict[str, Any] | None = None,
             params: dict[str, Any] | None = None) -> tuple[int, bytes]:
        """Basit HTTP — (status, body). form/urlencode, params=query."""
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(
                {k: v for k, v in params.items() if v is not None})
        body = data
        hdrs = {"User-Agent": _UA}
        if form is not None:
            body = urllib.parse.urlencode(
                {k: v for k, v in form.items() if v is not None}).encode()
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, data=body, headers=hdrs,
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    @staticmethod
    def _json(url: str, **kw) -> dict[str, Any]:
        code, raw = SocialAdapter._req(url, **kw)
        try:
            return json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return {"_http": code, "_raw": raw[:400].decode(
                "utf-8", "replace")}

    @staticmethod
    def _ok(resp: dict[str, Any]) -> bool:
        return resp.get("_http", 200) < 400 and "error" not in resp
