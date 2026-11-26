"""YouTube Data API v3 — video yükleme (Shorts dahil).

Gereksinim: OAuth2 refresh token + client_id/client_secret
(accounts.json). Token yenileme otomatik yapılır.

Akış: POST /upload/youtube/v3/videos?uploadType=resumable →
Location → PUT video bytes → video id → opsiyonel thumbnail.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .base import PostContent, PostResult, SocialAdapter, YT_API, YT_UPLOAD


class YouTubeAdapter(SocialAdapter):
    platform = "youtube"

    def limits(self) -> dict[str, Any]:
        return {"daily_upload_quota": 100,   # unverified app varsayımı
                "formats": ["video", "short"]}

    # -- OAuth --------------------------------------------------------------

    def _access_token(self) -> str:
        acc = self.account()
        rt = str(acc.get("refresh_token") or "")
        cid = str(acc.get("client_id") or "")
        sec = str(acc.get("client_secret") or "")
        if acc.get("access_token") and not acc.get("_token_expired"):
            return str(acc["access_token"])
        code, raw = SocialAdapter._req(
            "https://oauth2.googleapis.com/token",
            method="POST",
            form={"client_id": cid, "client_secret": sec,
                  "refresh_token": rt, "grant_type": "refresh_token"})
        tok = json.loads(raw.decode("utf-8", "replace"))
        if code != 200 or "access_token" not in tok:
            raise RuntimeError(f"Token yenileme hatası: {tok}")
        self.store.save(self.platform, access_token=tok["access_token"],
                        _token_expired=False)
        return tok["access_token"]

    # -- yayın ---------------------------------------------------------------

    def post(self, content: PostContent) -> PostResult:
        if not self.configured():
            return PostResult(False, self.platform,
                              error="Hesap bağlı değil — refresh_token + "
                                    "client_id + client_secret gerekli "
                                    "(Ayarlar → Sosyal Medya).")
        video = next((p for p in content.media_paths
                      if Path(p).suffix.lower() in
                      (".mp4", ".mov", ".mkv", ".webm")), None)
        if not video:
            video = next((u for u in content.media_urls
                          if u.lower().split("?")[0].endswith(
                              (".mp4", ".mov", ".webm"))), None)
        if not video:
            return PostResult(False, self.platform,
                              error="YouTube video yükleme ister — "
                                    "medya_paths'te video dosyası ver.")
        title = (content.title or content.text or "JarvisCore videosu")[:100]
        desc = content.text[:5000]
        tags = ",".join(content.tags[:30])
        is_short = content.kind == "short" or "#shorts" in desc.lower()
        if is_short and "#shorts" not in desc.lower():
            desc = (desc + " #Shorts").strip()
        try:
            token = self._access_token()
            meta = {"snippet": {"title": title, "description": desc,
                                "tags": content.tags[:30],
                                "categoryId": "22"},   # People & Blogs
                    "status": {"privacyStatus": "public",
                               "selfDeclaredMadeForKids": False}}
            # Resumable upload: init → Location header → PUT bytes
            size = self._media_size(video)
            loc = self._resumable_init(meta, token, size)
            if not loc:
                return PostResult(False, self.platform,
                                  error="Upload başlatılamadı")
            code, raw = self._resumable_put(loc, token, video, size)
            vid = ""
            try:
                vid = str(json.loads(raw.decode("utf-8", "replace"))
                          .get("id") or "")
            except ValueError:
                pass
            if code not in (200, 201) or not vid:
                return PostResult(False, self.platform,
                                  error=f"Yükleme hatası HTTP {code}: "
                                        f"{raw[:200]!r}")
            return PostResult(
                True, self.platform, post_id=vid,
                url=f"https://youtu.be/{vid}",
                data={"title": title, "kind": "short" if is_short
                      else "video"})
        except Exception as e:  # noqa: BLE001
            return PostResult(False, self.platform, error=str(e)[:300])

    def verify(self) -> tuple[bool, str]:
        if not self.configured():
            return False, ("refresh_token + client_id + client_secret "
                           "gerekli")
        try:
            token = self._access_token()
        except Exception as e:  # noqa: BLE001
            return False, f"token yenileme hatası: {str(e)[:120]}"
        d = self._json(f"{YT_API}/channels", params={
            "part": "snippet", "mine": "true",
            "access_token": token})
        items = d.get("items") or []
        if items:
            title = (items[0].get("snippet") or {}).get("title") or "kanal"
            return True, title
        return False, "kanal bulunamadı — token yetkisi eksik olabilir"

    # -- resumable yardımcılar ------------------------------------------------

    def _resumable_init(self, meta: dict, token: str,
                        size: int = 0) -> str:
        req = urllib.request.Request(
            f"{YT_UPLOAD}?uploadType=resumable&part=snippet,status",
            data=json.dumps(meta).encode(), method="POST",
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Length": str(size or 0),
                     "X-Upload-Content-Type": "video/*"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.headers.get("Location") or ""
        except Exception:
            return ""

    @staticmethod
    def _media_size(src: str) -> int:
        if src.startswith("http"):
            return 0   # chunked — Content-Length bilinmiyor
        return Path(src).stat().st_size

    def _resumable_put(self, loc: str, token: str, src: str,
                       size: int) -> tuple[int, bytes]:
        """S12 — parçalı (chunked) resumable PUT.

        Google büyük dosyalarda 308 ResumeIncomplete döner ve `Range`
        başlığıyla ne kadar aldığını bildirir. Parçalı gönderip bu
        başlığı takip ederek kaldığı yerden devam ederiz; bağlantı
        koparsa aynı `loc` üzerinden yeniden denenir.
        """
        chunk = 8 * 1024 * 1024     # 8 MiB — Google'ın 256 KiB katlarına uyar
        if src.startswith("http"):
            with urllib.request.urlopen(src, timeout=300) as r:
                data = r.read()
        else:
            data = Path(src).read_bytes()
        total = len(data)
        offset = 0
        last: tuple[int, bytes] = (0, b"")
        for _attempt in range(5):
            end = min(offset + chunk, total)
            body = data[offset:end]
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "video/*",
                "Content-Length": str(len(body)),
            }
            if total:
                headers["Content-Range"] = (
                    f"bytes {offset}-{end - 1}/{total}")
            req = urllib.request.Request(loc, data=body, method="PUT",
                                         headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=900) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                last = (e.code, e.read())
                if e.code != 308:
                    return last
                # Range: bytes=0-N → sunucu N+1 byte aldı
                received = e.headers.get("Range", "")
                m = re.search(r"bytes=0-(\d+)", received, re.I)
                if not m:
                    return last
                nxt = int(m.group(1)) + 1
                if nxt <= offset or nxt > total:
                    return last
                offset = nxt
            except (TimeoutError, OSError):
                # Bağlantı koptu — sunucuya kaç byte ulaştığını sor
                # (Content-Range: bytes */total, boş PUT).
                probe = urllib.request.Request(
                    loc, data=b"", method="PUT",
                    headers={"Authorization": f"Bearer {token}",
                             "Content-Length": "0",
                             "Content-Range": f"bytes */{total}"})
                try:
                    with urllib.request.urlopen(probe, timeout=60):
                        pass
                except urllib.error.HTTPError as pe:
                    m = re.search(r"bytes=0-(\d+)",
                                  pe.headers.get("Range", ""), re.I)
                    if m and int(m.group(1)) + 1 > offset:
                        offset = int(m.group(1)) + 1
                if offset >= total:
                    break
        return last
