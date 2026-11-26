"""İçerik Hattı — konu → araştırma → platform başına taslak → paylaşım.

Sosyal medya özellikinin üretim yarısı: kullanıcı "X hakkında
Instagram'a post at" dediğinde araştırma + LLM caption + opsiyonel
görsel üretimi tek pakette toplanır; paylaşım yine SOCIAL_POST
politikası ve onay akışından geçer.

Bağımlılıklar enjekte edilir (search/chat_fn/media) — testlerde
mock'lanır, üretimde app.py gerçek servisleri bağlar.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Any, Callable

from .base import PostContent, PostResult

# Platform başına caption kuralları — prompt'a ve ayrıştırmaya girer.
_PLATFORM_HINTS = {
    "instagram": (
        "Instagram caption'ı yaz: en fazla 2200 karakter, akıcı Türkçe, "
        "1-3 emoji, sonda 5-8 alakalı hashtag (#ile). Sadece caption "
        "metnini döndür — açıklama, başlık, tırnak işareti ekleme."),
    "youtube": (
        "YouTube Shorts videosu için başlık + açıklama üret. Tam olarak "
        "şu formatta döndür:\nBaşlık: <en fazla 100 karakter, tıklama "
        "çeken>\nAçıklama: <2-4 cümle, sonda 3-5 hashtag>\nBaşka hiçbir "
        "şey yazma."),
    "tiktok": (
        "TikTok caption'ı yaz: en fazla 2200 karakter, samimi Türkçe, "
        "kısa ve akılda kalıcı, 2-4 hashtag. Sadece caption metnini "
        "döndür."),
}

_HASHTAG_RE = re.compile(r"#(\w+)")


class ContentPipeline:
    """Konudan platforma özel paylaşım taslakları üretir."""

    def __init__(self, social, *,
                 search: Any = None,
                 chat_fn: Callable[[list[dict[str, str]]], str] | None = None,
                 media: Any = None,
                 journal: Callable[..., None] | None = None,
                 drafts: Any = None,
                 image_wait_seconds: int = 600) -> None:
        self.social = social
        self.search = search
        self.chat_fn = chat_fn
        self.media = media
        self.journal = journal or (lambda *a, **k: None)
        self.drafts = drafts          # DraftStore — taslak stüdyosu
        self.image_wait = image_wait_seconds
        # S11 — otomatik modda saatlik/günlük paylaşım limiti
        self._post_times: deque[float] = deque()
        self._post_lock = threading.Lock()

    # -- araştırma ---------------------------------------------------------

    def _research(self, topic: str) -> list[str]:
        """Web aramasıyla konu bağlamı — en fazla 3 sonuç, hata yutulur."""
        if self.search is None:
            return []
        try:
            results = self.search.search(topic, limit=3) or []
        except Exception:
            return []
        lines = []
        for r in results[:3]:
            title = str(r.get("title") or "").strip()
            snippet = str(r.get("snippet") or r.get("content")
                          or "").strip()
            url = str(r.get("url") or "").strip()
            if title or snippet:
                lines.append(f"- {title}: {snippet[:300]} ({url})")
        return lines

    # -- LLM caption ---------------------------------------------------------

    def _caption(self, platform: str, topic: str,
                 research: list[str]) -> str:
        """Platforma özel caption üretir; model yoksa/boşsa "" döner."""
        if self.chat_fn is None:
            return ""
        ctx = "\n".join(research) if research else "(araştırma yok)"
        messages = [
            {"role": "system", "content":
             "Sen sosyal medya içerik yazarısın. Verilen araştırma "
             "notlarına dayanarak özgün, dürüst ve platforma uygun "
             "içerik üretirsin. Araştırmada olmayan bilgiyi uydurma; "
             " emin olmadığın iddiadan kaçın."},
            {"role": "user", "content":
             f"Konu: {topic}\n\nPlatform: {platform}\n\n"
             f"Araştırma notları:\n{ctx}\n\n"
             f"Görev: {_PLATFORM_HINTS.get(platform, _PLATFORM_HINTS['instagram'])}"},
        ]
        try:
            out = self.chat_fn(messages)
        except Exception:
            return ""
        return str(out or "").strip()

    # -- taslak üretimi -------------------------------------------------------

    def produce(self, topic: str, platforms: list[str], *,
                with_image: bool = False,
                research: bool = True) -> dict[str, Any]:
        """Her platform için PostContent-e hazır taslak sözlüğü üretir.

        Dönen yapı::

            {"topic": str, "research": [str],
             "image": {"job_id","out"} | None,
             "drafts": {platform: {text,title,tags,kind,
                                   media_paths,media_urls,
                                   needs_video, note}}}
        """
        topic = " ".join(str(topic).split())[:300]
        plats = [p for p in (str(x).lower() for x in platforms)
                 if p in _PLATFORM_HINTS]
        if not topic:
            raise ValueError("Konu boş olamaz")
        if not plats:
            raise ValueError("Geçerli platform yok: "
                             + ", ".join(_PLATFORM_HINTS))

        notes = self._research(topic) if research else []
        img_job = self._start_image(topic) if with_image else None

        drafts: dict[str, dict[str, Any]] = {}
        for p in plats:
            raw = self._caption(p, topic, notes)
            drafts[p] = self._to_draft(p, topic, raw, img_job)

        self.journal("social",
                     f"İçerik hattı taslakları üretildi: {topic[:80]}",
                     data={"topic": topic, "platforms": plats,
                           "with_image": bool(img_job),
                           "research": len(notes)})
        pack = {"topic": topic, "research": notes,
                "image": img_job, "drafts": drafts}
        # Taslak stüdyosu: üretim anında kalıcılaşır — UI listeler,
        # kullanıcı düzenleyip sonra paylaşabilir.
        if self.drafts is not None:
            try:
                rec = self.drafts.add(pack)
                pack["draft_id"] = rec["id"]
            except Exception:
                pass
        return pack

    def _start_image(self, topic: str) -> dict[str, Any] | None:
        """ComfyUI görsel işini arka planda başlatır; yoksa None."""
        if self.media is None:
            return None
        try:
            prompt = (f"{topic} — sosyal medya gönderisi için temiz, "
                      "modern, yüksek kaliteli görsel; metin yok, "
                      "şık kompozisyon")
            res = self.media.generate_image(prompt)
            if res.get("ok") and res.get("job_id"):
                return {"job_id": res["job_id"], "out": res.get("out")}
        except Exception:
            pass
        return None

    def _to_draft(self, platform: str, topic: str, raw: str,
                  img_job: dict | None) -> dict[str, Any]:
        """Ham model çıktısını platform taslağına çevirir."""
        draft: dict[str, Any] = {"text": "", "title": "", "tags": [],
                                 "kind": "post", "media_paths": [],
                                 "media_urls": [], "note": ""}
        if platform == "youtube":
            title, desc = self._parse_yt(raw)
            draft["title"] = title or topic[:100]
            draft["text"] = desc or raw
            draft["kind"] = "short"
            draft["needs_video"] = True
            draft["note"] = ("YouTube video ister — caption hazır; "
                             "video dosyasını paylaşım anında ekle.")
        else:
            draft["text"] = raw or topic
            draft["tags"] = [t.lower() for t in
                             _HASHTAG_RE.findall(raw or "")][:10]
            draft["kind"] = ("reel" if platform == "instagram" else
                             "video" if platform == "tiktok" else "post")
            # IG reels video ister; görsel varsa feed postu daha güvenli
            if platform == "instagram" and img_job:
                draft["kind"] = "post"
            draft["needs_video"] = (platform == "tiktok")
            if platform == "tiktok":
                draft["note"] = ("TikTok video post ister — caption "
                                 "hazır; video dosyası gerekli.")
        # Görsel dosyası hazırsa (job bittiyse) doğrudan ekle;
        # bitmediyse materialize() bekler.
        if img_job and platform in ("instagram", "tiktok"):
            draft["media_paths"] = []  # materialize doldurur
            draft["_image_out"] = img_job.get("out")
            draft["_image_job"] = img_job.get("job_id")
        return draft

    @staticmethod
    def _parse_yt(raw: str) -> tuple[str, str]:
        title = desc = ""
        for line in (raw or "").splitlines():
            low = line.strip().lower()
            if low.startswith("başlık:") or low.startswith("title:"):
                title = line.split(":", 1)[1].strip()
            elif low.startswith("açıklama:") or \
                    low.startswith("description:"):
                desc = line.split(":", 1)[1].strip()
        if not desc and raw:
            desc = raw.strip()
        return title[:100], desc

    # -- paylaşım ------------------------------------------------------------

    def to_post_content(self, draft: dict[str, Any]) -> PostContent:
        return PostContent(
            text=draft.get("text") or "",
            title=draft.get("title") or "",
            media_paths=[p for p in (draft.get("media_paths") or [])
                         if p],
            media_urls=draft.get("media_urls") or [],
            kind=draft.get("kind") or "post",
            tags=draft.get("tags") or [])

    def materialize(self, draft: dict[str, Any],
                    timeout: int | None = None) -> dict[str, Any]:
        """Taslağı paylaşılabilir hale getirir: bekleyen görsel işini
        bitirir ve media_paths'e ekler. Draft sözlüğünü günceller."""
        job_id = draft.get("_image_job")
        out = draft.get("_image_out")
        if job_id and out and self.media is not None:
            deadline = time.time() + (timeout or self.image_wait)
            while time.time() < deadline:
                try:
                    st = self.media.job_status(job_id) or {}
                except Exception:
                    st = {}
                status = st.get("status")
                if status == "done" and out:
                    from pathlib import Path
                    if Path(out).exists():
                        draft["media_paths"] = [out]
                    break
                if status in ("failed", "error", "cancelled"):
                    break
                time.sleep(2)
        draft.pop("_image_job", None)
        draft.pop("_image_out", None)
        return draft

    def _limit_reached(self) -> str:
        """S11 — otomatik modda saatlik/günlük paylaşım limiti.

        Limit ayarları 'policy' grubundadır; 0 veya ayar okunamadıysa
        sınırsız kabul edilir (mevcut davranış korunur).
        """
        try:
            from jarviscore.server import app as _srv
            st = getattr(_srv, "settings", None)
            if st is None:
                return ""
            hour = int(st.get("policy", "social_max_posts_hour", 0) or 0)
            day = int(st.get("policy", "social_max_posts_day", 0) or 0)
        except Exception:
            return ""
        if not hour and not day:
            return ""
        now = time.time()
        with self._post_lock:
            self._post_times = deque(t for t in self._post_times
                                     if now - t < 86400)
            if day and len(self._post_times) >= day:
                return "Günlük paylaşım limiti doldu"
            if hour and sum(1 for t in self._post_times
                            if now - t < 3600) >= hour:
                return "Saatlik paylaşım limiti doldu"
            self._post_times.append(now)
        return ""

    def publish(self, drafts: dict[str, dict[str, Any]], *,
                approved: bool = False,
                draft_id: str | None = None
                ) -> dict[str, PostResult]:
        """Tüm platform taslaklarını paylaşır; sonuçları platforma göre
        döndürür. Politika onayı çağıranın sorumluluğu."""
        limit_err = self._limit_reached()
        if limit_err:
            self.journal("system", "Sosyal paylaşım limiti", {
                "reason": limit_err})
            return {p: PostResult(platform=p, ok=False, error=limit_err)
                    for p in drafts}
        results: dict[str, PostResult] = {}
        for platform, draft in drafts.items():
            d = self.materialize(dict(draft))
            res = self.social.post(platform, self.to_post_content(d),
                                   approved=approved)
            results[platform] = res
        if self.drafts is not None and draft_id:
            try:
                ok_all = all(r.ok for r in results.values())
                self.drafts.set_status(
                    draft_id,
                    "paylaşıldı" if ok_all else "kısmen-paylaşıldı",
                    results={p: r.to_dict() for p, r in results.items()})
            except Exception:
                pass
        return results


# Üretim singleton'u — app.py bağlar; döngüsel import olmaması için
# tembel erişim kullanılır.
_pipeline: ContentPipeline | None = None
_pipeline_lock = threading.Lock()


def get_pipeline() -> ContentPipeline | None:
    return _pipeline


def set_pipeline(pipe: ContentPipeline | None) -> None:
    global _pipeline
    with _pipeline_lock:
        _pipeline = pipe
