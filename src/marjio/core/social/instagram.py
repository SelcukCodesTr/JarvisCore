"""Instagram Content Publishing API (Facebook Graph API).

Gereksinim: Business/Creator hesap + bağlı Facebook Sayfası +
uzun ömürlü sayfa token'ı (accounts.json: ig_user_id, access_token).

Akış: /media (container) → /media_publish → /{id}?fields=permalink.
Görsel/video için PUBLIC URL gerekir — yerel dosyalar hosting.py
üzerinden geçici host'a yüklenir (social.media_host ayarı).
"""

from __future__ import annotations

import time
import urllib.parse
from pathlib import Path
from typing import Any

from . import hosting
from .base import IG_API, PostContent, PostResult, SocialAdapter

_MAX_VIDEO_MB = 300


class InstagramAdapter(SocialAdapter):
    platform = "instagram"

    def limits(self) -> dict[str, Any]:
        return {"caption_max": 2200, "max_media": 10,
                "formats": ["image", "video", "reel", "carousel", "story"]}

    # -- yardımcılar --------------------------------------------------------

    def _ig_id(self) -> str:
        return str(self.account().get("ig_user_id") or "")

    def _token(self) -> str:
        return str(self.account().get("access_token") or "")

    def _create_container(self, *, media_url: str, caption: str,
                          media_type: str | None = None,
                          is_carousel_item: bool = False,
                          cover_url: str | None = None) -> dict[str, Any]:
        form: dict[str, Any] = {
            "access_token": self._token(),
            "caption": caption[:2200],
        }
        if media_type:
            form["media_type"] = media_type
        if media_url.lower().endswith((".mp4", ".mov")) or media_type in (
                "REELS", "VIDEO"):
            form["video_url"] = media_url
        else:
            form["image_url"] = media_url
        if is_carousel_item:
            form["is_carousel_item"] = "true"
        if cover_url:
            form["cover_url"] = cover_url
        return self._json(f"{IG_API}/{self._ig_id()}/media",
                          method="POST", form=form, timeout=60)

    def _container_ready(self, cid: str, wait_s: float = 120) -> bool:
        """Video/Reel container'ı IN_PROGRESS'ten FINISHED'e bekler."""
        deadline = time.time() + wait_s
        while time.time() < deadline:
            st = self._json(
                f"{IG_API}/{cid}",
                params={"fields": "status_code", "access_token": self._token()})
            code = str(st.get("status_code") or "").upper()
            if code == "FINISHED" or code == "PUBLISHED":
                return True
            if code == "ERROR" or "error" in st:
                return False
            time.sleep(3)
        return False

    def _publish(self, creation_id: str) -> dict[str, Any]:
        return self._json(
            f"{IG_API}/{self._ig_id()}/media_publish",
            method="POST",
            form={"creation_id": creation_id,
                  "access_token": self._token()}, timeout=60)

    def _permalink(self, media_id: str) -> str:
        st = self._json(
            f"{IG_API}/{media_id}",
            params={"fields": "permalink", "access_token": self._token()})
        return str(st.get("permalink") or "")

    def verify(self) -> tuple[bool, str]:
        if not self.configured():
            return False, "ig_user_id + access_token gerekli"
        d = self._json(f"{IG_API}/me", params={
            "fields": "id,username", "access_token": self._token()})
        if "error" in d:
            return False, str((d.get("error") or {})
                              .get("message") or d)[:140]
        return True, f"@{d.get('username') or d.get('id') or '?'}"

    # -- yayın ---------------------------------------------------------------

    def post(self, content: PostContent) -> PostResult:
        if not self.configured():
            return PostResult(False, self.platform,
                              error="Hesap bağlı değil — ig_user_id + "
                                    "access_token gerekli (Ayarlar → "
                                    "Sosyal Medya).")
        urls = list(content.media_urls)
        for mp in content.media_paths[:10]:
            try:
                hosted = hosting.ensure_public(mp)
            except Exception as e:  # noqa: BLE001
                return PostResult(False, self.platform,
                                  error=f"Medya host edilemedi ({mp}): {e}")
            if hosted:
                urls.append(hosted)
        if not urls:
            return PostResult(False, self.platform,
                              error="Instagram post için görsel/video "
                                    "gerekli — metin-only desteklenmez.")
        caption = content.text or content.title
        try:
            if len(urls) == 1:
                is_video = urls[0].lower().endswith((".mp4", ".mov")) \
                    or content.kind in ("reel", "video")
                cont = self._create_container(
                    media_url=urls[0], caption=caption,
                    media_type="REELS" if is_video else None)
                cid = str(cont.get("id") or "")
                if not cid:
                    return PostResult(False, self.platform,
                                      error=f"Container hatası: {cont}")
                if is_video and not self._container_ready(cid):
                    return PostResult(False, self.platform,
                                      error="Video işlenemedi "
                                            "(container zaman aşımı).")
                pub = self._publish(cid)
                mid = str(pub.get("id") or "")
                if not mid:
                    return PostResult(False, self.platform,
                                      error=f"Yayın hatası: {pub}")
                return PostResult(True, self.platform, post_id=mid,
                                  url=self._permalink(mid),
                                  data={"container": cid})
            # Carousel: çocuk container'lar → ebeveyn → publish
            children = []
            for u in urls:
                c = self._create_container(
                    media_url=u, caption="", is_carousel_item=True)
                cid = str(c.get("id") or "")
                if not cid:
                    return PostResult(False, self.platform,
                                      error=f"Carousel öğesi hatası: {c}")
                children.append(cid)
            parent = self._json(
                f"{IG_API}/{self._ig_id()}/media",
                method="POST",
                form={"media_type": "CAROUSEL",
                      "children": ",".join(children),
                      "caption": caption[:2200],
                      "access_token": self._token()}, timeout=60)
            pcid = str(parent.get("id") or "")
            if not pcid:
                return PostResult(False, self.platform,
                                  error=f"Carousel hatası: {parent}")
            pub = self._publish(pcid)
            mid = str(pub.get("id") or "")
            if not mid:
                return PostResult(False, self.platform,
                                      error=f"Yayın hatası: {pub}")
            return PostResult(True, self.platform, post_id=mid,
                              url=self._permalink(mid),
                              data={"children": children})
        except Exception as e:  # noqa: BLE001 — API sınırı
            return PostResult(False, self.platform, error=str(e)[:300])
