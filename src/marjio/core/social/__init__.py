"""Sosyal medya yayınlama — Instagram / YouTube / TikTok adaptörleri.

Her platform kendi API'siyle konuşur; içerik paketi (metin + medya)
platforma özel kurallara çevrilir. Tüm yayınlar PolicyEngine'deki
SOCIAL_POST eyleminden geçer ve journal'a düşer — token'lar asla
loglanmaz.
"""

from .service import SocialService  # noqa: F401
