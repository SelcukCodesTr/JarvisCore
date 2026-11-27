"""Sosyal medya servisi — adaptör kayıt defteri + güvenlik katmanı.

- Platform başına günlük post limiti (rate limit)
- Aynı içerik hash'inin tekrar paylaşımını engelleme (dedupe)
- PolicyEngine SOCIAL_POST kapısından geçirme çağıranın işi;
  servis yalnızca iş mantığını ve kayıt tutmayı yapar
- Her sonuç journal'a (sağlanan callable ile) düşer — token yok
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Callable

from .base import PostContent, PostResult, SocialAdapter
from .credentials import CredentialStore, PLATFORMS
from .instagram import InstagramAdapter
from .tiktok import TikTokAdapter
from .youtube import YouTubeAdapter

_STATE_FILE = "state.json"


class SocialService:
    def __init__(self, directory: str | Path | None = None,
                 journal: Callable[..., None] | None = None) -> None:
        self.store = CredentialStore(directory)
        self.journal = journal or (lambda *a, **k: None)
        self.adapters: dict[str, SocialAdapter] = {
            "instagram": InstagramAdapter(self.store),
            "youtube": YouTubeAdapter(self.store),
            "tiktok": TikTokAdapter(self.store),
        }
        self._state_path = self.store.dir / _STATE_FILE
        self._state = self._load_state()

    # -- durum ----------------------------------------------------------------

    def _load_state(self) -> dict[str, Any]:
        try:
            return json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"posts": {}, "seen_hashes": {}}

    def _save_state(self) -> None:
        try:
            self._state_path.write_text(
                json.dumps(self._state, ensure_ascii=False, indent=1),
                encoding="utf-8")
        except OSError:
            pass

    def verify(self, platform: str) -> tuple[bool, str]:
        """Adaptörün kimlik doğrulamasını çalıştırır."""
        ad = self.adapters.get(platform)
        if not ad:
            return False, f"Bilinmeyen platform: {platform}"
        try:
            return ad.verify()
        except Exception as e:  # noqa: BLE001
            return False, str(e)[:160]

    def status(self) -> dict[str, Any]:
        return {
            "accounts": {p: a.status() for p, a in self.adapters.items()},
            "posts_today": {
                p: self._today_count(p) for p in PLATFORMS},
        }

    # -- limitler ---------------------------------------------------------------

    def _today_count(self, platform: str) -> int:
        day = time.strftime("%Y-%m-%d")
        return int((self._state.get("posts", {})
                    .get(platform, {}).get(day, 0)))

    def _limits(self) -> dict[str, int]:
        """Platform başına günlük post tavanı — settings'ten override
        edilebilir; varsayılanlar muhafazakâr."""
        return {"instagram": 25, "youtube": 10, "tiktok": 10}

    def _content_hash(self, content: PostContent) -> str:
        h = hashlib.sha1()
        h.update((content.text + "|" + content.title).encode())
        for m in content.media_paths + content.media_urls:
            h.update(m.encode())
        return h.hexdigest()[:16]

    # -- yayın -------------------------------------------------------------------

    def post(self, platform: str, content: PostContent,
             *, approved: bool = False) -> PostResult:
        """İçeriği platforma gönder. Çağıran PolicyEngine'den
        onay/allowed kararını almış olmalı — burada tekrar sorulmaz."""
        ad = self.adapters.get(platform)
        if not ad:
            return PostResult(False, platform,
                              error=f"Bilinmeyen platform: {platform}")
        if not ad.configured():
            return PostResult(False, platform,
                              error=f"{platform} hesabı bağlı değil.")

        # Rate limit
        limit = self._limits().get(platform, 5)
        if self._today_count(platform) >= limit:
            return PostResult(False, platform,
                              error=f"Günlük limit doldu "
                                    f"({limit} post/gün).")

        # Dedupe — aynı içerik aynı gün tekrar atılmasın
        ch = self._content_hash(content)
        seen = self._state.setdefault("seen_hashes", {})
        day_key = time.strftime("%Y-%m-%d")
        if seen.get(ch) == day_key:
            return PostResult(False, platform,
                              error="Aynı içerik bugün zaten paylaşıldı.")

        res = ad.post(content)
        # Başarılıysa sayaç + hash işaretle + journal
        if res.ok:
            day_posts = self._state.setdefault("posts", {}) \
                .setdefault(platform, {})
            day_posts[day_key] = int(day_posts.get(day_key, 0)) + 1
            seen[ch] = day_key
            self._save_state()
            self.journal("social",
                         f"{platform} post paylaşıldı: {res.url or res.post_id}",
                         data={"platform": platform, "post_id": res.post_id,
                               "url": res.url, "kind": content.kind,
                               "approved": approved})
        else:
            self.journal("system",
                         f"{platform} post başarısız: {res.error[:160]}",
                         data={"platform": platform, "error": res.error[:300]})
        return res
