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

# Platform başına alan karakter tavanları — platform reddetmeden önce
# biz yakalayalım (IG caption 2200, YT başlık 100 / açıklama 5000).
CHAR_LIMITS: dict[str, dict[str, int]] = {
    "instagram": {"text": 2200},
    "youtube": {"title": 100, "text": 5000},
    "tiktok": {"text": 2200},
}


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
            "limits": self._limits(),
            "token_age": {p: self._token_age(p) for p in PLATFORMS},
            "last_posts": self._state.get("last_posts", {}),
            "char_limits": CHAR_LIMITS,
        }

    # -- token yaşı -----------------------------------------------------------
    #
    # Token ömürleri platforma göre farklı: IG uzun ömürlü sayfa token'ı
    # ~60 gün, TikTok access token ~24 saat, YT refresh token iptal
    # edilene dek. `updated_at` güncellenme zamanıdır — token'ın
    # "ne zaman alındığı"na en yakın sinyal budur.
    _TOKEN_TTL_DAYS = {"instagram": 60, "tiktok": 1, "youtube": None}

    def _token_age(self, platform: str) -> dict[str, Any]:
        acc = self.store.get(platform) or {}
        ts = float(acc.get("updated_at") or 0)
        if not ts or not self.store.configured(platform):
            return {"age_days": None, "ttl_days":
                    self._TOKEN_TTL_DAYS.get(platform),
                    "warn": ""}
        age = (time.time() - ts) / 86400.0
        ttl = self._TOKEN_TTL_DAYS.get(platform)
        warn = ""
        if ttl and age >= ttl:
            warn = (f"token süresi dolmuş görünüyor ({age:.0f} gün "
                    f"> {ttl} gün) — yenileyip 'doğrula' ile test et")
        elif ttl and age >= ttl * 0.8:
            warn = (f"token {ttl - age:.0f} güne kadar geçerli görünüyor "
                    f"({age:.0f}/{ttl} gün) — yenilemek iyi olur")
        return {"age_days": round(age, 1),
                "ttl_days": ttl, "warn": warn}

    # -- son paylaşımlar ---------------------------------------------------------

    def _note_last_post(self, platform: str, res: PostResult) -> None:
        last = self._state.setdefault("last_posts", {})
        last[platform] = {"ts": time.time(), "ok": bool(res.ok),
                          "url": res.url or "", "error": res.error[:200],
                          "post_id": res.post_id}
        # Platform başına son 10 kayıt — liste büyümesin
        hist = self._state.setdefault("post_history", {}).setdefault(
            platform, [])
        hist.append({"ts": time.time(), "ok": bool(res.ok),
                     "url": res.url or "", "error": res.error[:200]})
        del hist[:-10]

    # -- limitler ---------------------------------------------------------------

    def _today_count(self, platform: str) -> int:
        day = time.strftime("%Y-%m-%d")
        return int((self._state.get("posts", {})
                    .get(platform, {}).get(day, 0)))

    _DEFAULT_LIMITS = {"instagram": 25, "youtube": 10, "tiktok": 10}

    def _limits(self) -> dict[str, int]:
        """Platform başına günlük post tavanı — policy.social_daily_<p>
        ayarından okunur; ayar yoksa/0 ise yerleşik varsayılan."""
        out = dict(self._DEFAULT_LIMITS)
        try:
            from marjio.server import app as _srv  # noqa: PLC0415
            st = getattr(_srv, "settings", None)
            if st is not None:
                for p in PLATFORMS:
                    v = int(st.get("policy",
                                   f"social_daily_{p}", 0) or 0)
                    if v > 0:
                        out[p] = v
        except Exception:  # noqa: BLE001
            pass
        return out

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
        # Her sonuç kaydedilir — başarılı da başarısız da
        self._note_last_post(platform, res)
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
        self._save_state()
        return res
