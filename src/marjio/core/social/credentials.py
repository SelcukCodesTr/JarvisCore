"""Sosyal hesap kimlik bilgisi deposu — data/social/accounts.json.

Token'lar bu dosyada tutulur; journal'a, log'a veya API yanıtlarına
ASLA yazılmaz. Dosya data/ altında olduğu için zaten kullanıcı
verisi sayılır; ayrıca token alanları maskeleme için ayrı tutulur.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

PLATFORMS = ("instagram", "youtube", "tiktok")

_DEFAULT_DIR = Path(__file__).resolve().parents[3] / "data" / "social"
_DPAPI_ENTROPY = b"marjio-social-v1"
_SECRET_SUFFIXES = ("token", "secret", "key", "password", "passwd",
                    "credential")


def _is_secret(k: str) -> bool:
    return k.lower().endswith(_SECRET_SUFFIXES)


def _enc(v: Any) -> Any:
    if not isinstance(v, str) or not v:
        return v
    try:
        from marjio.core import dpapi  # noqa: PLC0415
        return dpapi.protect(v, entropy=_DPAPI_ENTROPY)
    except Exception:  # noqa: BLE001
        return v


def _dec(v: Any) -> Any:
    if not isinstance(v, str) or not v:
        return v
    try:
        from marjio.core import dpapi  # noqa: PLC0415
        return dpapi.unprotect(v, entropy=_DPAPI_ENTROPY)
    except Exception:  # noqa: BLE001
        return v


class CredentialStore:
    """Platform başına tek hesap kaydı: token'lar + meta."""

    def __init__(self, directory: str | Path | None = None) -> None:
        self.dir = Path(directory) if directory else _DEFAULT_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self._file = self.dir / "accounts.json"
        self._lock = threading.Lock()

    # -- iç ----------------------------------------------------------------

    def _read(self) -> dict[str, dict[str, Any]]:
        """Disk kaydını okur; sır alanlarını DPAPI'den çözer.
        Düz metin eski kayıtlar da çalışır (unprotect passthrough)."""
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                out = {}
                for k, v in raw.items():
                    if not isinstance(v, dict):
                        continue
                    out[k] = {kk: (_dec(vv) if _is_secret(kk) else vv)
                              for kk, vv in v.items()}
                return out
        except (OSError, ValueError):
            pass
        return {}

    def _write(self, data: dict[str, dict[str, Any]]) -> None:
        disk = {p: {k: (_enc(v) if _is_secret(k) else v)
                    for k, v in acc.items()}
                for p, acc in data.items()}
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps(disk, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self._file)
        try:
            os.chmod(self._file, 0o600)
        except OSError:
            pass

    # -- genel ------------------------------------------------------------

    def get(self, platform: str) -> dict[str, Any] | None:
        """Platform hesabı; yoksa None. Token alanları dahil tam kayıt."""
        return self._read().get(platform)

    def all(self) -> dict[str, dict[str, Any]]:
        return self._read()

    def configured(self, platform: str) -> bool:
        """Yayın için gereken asgari alanlar dolu mu?"""
        acc = self.get(platform)
        if not acc:
            return False
        need = _REQUIRED_FIELDS.get(platform, ())
        return all(str(acc.get(k) or "").strip() for k in need)

    def save(self, platform: str, **fields: Any) -> dict[str, Any]:
        """Alanları birleştirip kaydet (token yenileme dostu)."""
        if platform not in PLATFORMS:
            raise ValueError(f"Bilinmeyen platform: {platform}")
        with self._lock:
            data = self._read()
            cur = data.get(platform) or {}
            for k, v in fields.items():
                if v is None:
                    continue
                if v == "":
                    cur.pop(k, None)      # boş string = alanı temizle
                else:
                    cur[k] = v
            cur["updated_at"] = time.time()
            data[platform] = cur
            self._write(data)
            return dict(cur)

    def remove(self, platform: str) -> bool:
        with self._lock:
            data = self._read()
            if platform not in data:
                return False
            del data[platform]
            self._write(data)
            return True

    def public_view(self) -> dict[str, dict[str, Any]]:
        """Token'sız görünüm — UI/status için."""
        out: dict[str, dict[str, Any]] = {}
        for p, acc in self._read().items():
            out[p] = {k: v for k, v in acc.items()
                      if not k.lower().endswith(
                          ("token", "secret", "key", "password",
                           "passwd", "credential"))}
        return out


# Yayın için zorunlu alanlar (platform başına)
_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    # Graph API: IG business hesabı + uzun ömürlü sayfa token'ı
    "instagram": ("ig_user_id", "access_token"),
    # YouTube Data API v3: OAuth2 refresh token + client bilgisi
    "youtube": ("refresh_token", "client_id", "client_secret"),
    # TikTok Content Posting API: OAuth2 token + açık hesap
    "tiktok": ("access_token", "open_id"),
}
