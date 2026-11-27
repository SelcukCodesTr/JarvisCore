"""TikTok Content Posting API.

Gereksinim: OAuth2 access_token + open_id (accounts.json).

İki mod:
- DIRECT_POST: herkese açık post — TikTok audit onayı GEREKİR
  (onaysız uygulama public post atamaz, API reddeder).
- UPLOAD ("Send to TikTok"): video kullanıcının TikTok uygulamasına
  taslak olarak düşer — audit'siz çalışır, son gönderme kullanıcıda.

varsayılan privacy_level: SELF_ONLY (audit'siz direct post için
zorunlu; public için "PUBLIC_TO_EVERYONE").
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from . import hosting
from .base import PostContent, PostResult, SocialAdapter, TT_API

_TT_OAUTH = "https://open.tiktokapis.com/v2/oauth/token/"
# TikTok access_token ~24 saat yaşar; refresh_token ~1 yıl.
# Süresi dolan token'la post atılamaz — çağrı öncesi yenilenir.
_AUTH_CODES = {"access_token_invalid", "invalid_token", "token_expired",
               "unauthorized", "auth_failed"}

_PRIVACY = {
    "public": "PUBLIC_TO_EVERYONE",
    "friends": "MUTUAL_FOLLOW_FRIENDS",
    "private": "SELF_ONLY",
}


class TikTokAdapter(SocialAdapter):
    platform = "tiktok"

    def limits(self) -> dict[str, Any]:
        return {"formats": ["video", "photo"],
                "note": "Public post TikTok audit onayı ister; "
                        "UPLOAD modu audit'siz çalışır (taslak)."}

    def _token(self) -> str:
        return str(self.account().get("access_token") or "")

    @staticmethod
    def _auth_failed(resp: dict[str, Any]) -> bool:
        err = resp.get("error") or {}
        code = str(err.get("code") or "").lower()
        return resp.get("_http") == 401 or code in _AUTH_CODES \
            or "token" in code

    def _refresh(self) -> bool:
        """refresh_token ile access_token yeniler; başarılıysa
        accounts.json'a yazar. Gerekli alanlar yoksa False."""
        acc = self.account()
        ck = str(acc.get("client_key") or acc.get("client_id") or "")
        cs = str(acc.get("client_secret") or "")
        rt = str(acc.get("refresh_token") or "")
        if not (ck and cs and rt):
            return False
        resp = self._json(_TT_OAUTH, method="POST",
                          headers={"Content-Type":
                                   "application/json; charset=UTF-8"},
                          data=json.dumps({
                              "client_key": ck, "client_secret": cs,
                              "grant_type": "refresh_token",
                              "refresh_token": rt}).encode(),
                          timeout=30)
        data = resp.get("data") or {}
        tok = data.get("access_token")
        if not tok:
            return False
        fields: dict[str, Any] = {
            "access_token": tok,
            "token_expires_at": time.time()
            + int(data.get("expires_in") or 86400)}
        if data.get("refresh_token"):
            fields["refresh_token"] = data["refresh_token"]
        self.store.save(self.platform, **fields)
        return True

    def _call(self, fn, *args, **kw):
        """Tek seferlik auth-hatası yenileme sarmalayıcısı."""
        resp = fn(*args, **kw)
        if self._auth_failed(resp) and self._refresh():
            resp = fn(*args, **kw)
        return resp

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._json(f"{TT_API}{path}", method="POST",
                          headers={"Authorization": f"Bearer {self._token()}",
                                   "Content-Type": "application/json; "
                                   "charset=UTF-8"},
                          data=json.dumps(payload).encode(), timeout=60)

    def verify(self) -> tuple[bool, str]:
        if not self.configured():
            return False, "access_token + open_id gerekli"
        def _fetch() -> dict[str, Any]:
            # Bearer token çağrı anında okunur — refresh sonrası
            # ikinci deneme yeni token'ı kullanır.
            return self._json(f"{TT_API}/user/info/",
                              params={"fields": "open_id,display_name"},
                              headers={"Authorization":
                                       f"Bearer {self._token()}"})
        resp = self._call(_fetch)
        user = (resp.get("data") or {}).get("user") or {}
        if user.get("display_name") or user.get("open_id"):
            return True, str(user.get("display_name")
                             or user.get("open_id"))
        return False, f"doğrulanamadı: {str(resp.get('error') or resp)[:140]}"

    def _find_video(self, content: PostContent) -> str | None:
        for p in content.media_paths:
            if Path(p).suffix.lower() in (".mp4", ".mov", ".webm"):
                return p
        for u in content.media_urls:
            if u.lower().split("?")[0].endswith((".mp4", ".mov", ".webm")):
                return u
        return None

    def post(self, content: PostContent) -> PostResult:
        if not self.configured():
            return PostResult(False, self.platform,
                              error="Hesap bağlı değil — access_token + "
                                    "open_id gerekli (Ayarlar → "
                                    "Sosyal Medya).")
        video = self._find_video(content)
        if not video:
            return PostResult(False, self.platform,
                              error="TikTok video post ister — "
                                    "medya_paths'te video ver.")
        acc = self.account()
        # post_mode: DIRECT_POST (public, audit gerekir) veya
        # UPLOAD (kullanıcının uygulamasına taslak — audit'siz)
        mode = str(acc.get("post_mode") or "upload").lower()
        direct = mode == "direct"
        privacy = _PRIVACY.get(str(acc.get("privacy") or "private").lower(),
                               "SELF_ONLY")
        try:
            source = video
            if not video.startswith("http"):
                source = hosting.ensure_public(video)
            title = (content.title or content.text or "")[:2200]
            payload: dict[str, Any] = {
                "post_info": {
                    "title": title,
                    "privacy_level": privacy,
                    "disable_duet": False,
                    "disable_comment": False,
                    "disable_stitch": False,
                },
                "source_info": {
                    "source": "PULL_FROM_URL",
                    "video_url": source,
                },
                "post_mode": "DIRECT_POST" if direct else "UPLOAD",
                "media_type": "VIDEO",
            }
            resp = self._call(self._post, "/post/publish/video/init/",
                              payload)
            data = resp.get("data") or {}
            if resp.get("error", {}).get("code") not in (None, "ok") \
                    or not data.get("publish_id"):
                return PostResult(False, self.platform,
                                  error=f"TikTok init hatası: "
                                        f"{resp.get('error') or data}")
            return PostResult(
                True, self.platform,
                post_id=str(data.get("publish_id") or ""),
                url="",   # publish_id → durum sorgusu ayrı adım
                data={"mode": "direct" if direct else "upload",
                      "privacy": privacy,
                      "publish_id": data.get("publish_id")})
        except Exception as e:  # noqa: BLE001
            return PostResult(False, self.platform, error=str(e)[:300])
