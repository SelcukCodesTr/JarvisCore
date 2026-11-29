"""Hesap bağlantıları — Gmail, GitHub, OpenAI vb. dış servis kimlikleri.

Sosyal medya platformları (instagram/youtube/tiktok) kendi
CredentialStore'larında yaşar; bu modül sosyal OLMAYAN servisler için
genel depo + doğrulama (verify) katmanıdır.

Token'lar data/connections.json altında saklanır; journal'a ve
public görünüme ASLA yazılmaz.
"""

from __future__ import annotations

import imaplib
import json
import os
import threading
import time
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, Callable

_DEFAULT_DIR = Path(__file__).resolve().parents[3] / "data" / "connections"


# ---------------------------------------------------------------------------
# Doğrulayıcılar — her biri (fields) → (ok, detay) döner.
# ---------------------------------------------------------------------------

def _verify_github(f: dict[str, str]) -> tuple[bool, str]:
    tok = f.get("token", "")
    if not tok:
        return False, "token gerekli"
    req = urllib.request.Request(
        "https://api.github.com/user",
        headers={"Authorization": f"Bearer {tok}",
                 "Accept": "application/vnd.github+json",
                 "User-Agent": "Marjio/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode())
        return True, f"@{d.get('login', '?')}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} — token geçersiz olabilir"
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:120]


def _verify_gmail(f: dict[str, str]) -> tuple[bool, str]:
    """Uygulama şifresi ile IMAP girişi dener."""
    email = f.get("email", "")
    pw = f.get("app_password", "").replace(" ", "")
    if not email or not pw:
        return False, "email + app_password gerekli"
    try:
        m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=15)
        m.login(email, pw)
        m.logout()
        return True, email
    except Exception as e:  # noqa: BLE001
        return False, f"IMAP girişi başarısız: {str(e)[:100]}"


def _verify_openai(f: dict[str, str]) -> tuple[bool, str]:
    key = f.get("api_key", "")
    if not key:
        return False, "api_key gerekli"
    req = urllib.request.Request(
        "https://api.openai.com/v1/models",
        headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode())
        n = len(d.get("data") or [])
        return True, f"{n} model erişilebilir"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} — anahtar geçersiz olabilir"
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:120]


def _verify_anthropic(f: dict[str, str]) -> tuple[bool, str]:
    key = f.get("api_key", "")
    if not key:
        return False, "api_key gerekli"
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/models",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode())
        return True, f"{len(d.get('data') or [])} model erişilebilir"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} — anahtar geçersiz olabilir"
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:120]


def _verify_oauth(url: str, token_key: str = "access_token",
                  detail: str = "") -> Callable[[dict[str, str]],
                                                tuple[bool, str]]:
    """Bearer token ile userinfo ucunu yoklayan doğrulayıcı üretir."""

    def _v(f: dict[str, str]) -> tuple[bool, str]:
        tok = f.get(token_key, "") or f.get("token", "")
        if not tok:
            return False, "access_token gerekli"
        req = urllib.request.Request(
            url, headers={"Authorization": f"Bearer {tok}",
                          "Accept": "application/json",
                          "User-Agent": "Marjio/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return False, f"HTTP {e.code} — token geçersiz olabilir"
        except Exception as e:  # noqa: BLE001
            return False, str(e)[:120]
        who = (d.get("name") or d.get("login")
               or (d.get("data") or {}).get("user", {}).get("username")
               or d.get("username") or "?")
        return True, f"{who}{detail}"

    return _v


# ---------------------------------------------------------------------------
# Servis kayıt defteri — yeni servis = bir dict girdisi.
# ---------------------------------------------------------------------------

SERVICES: dict[str, dict[str, Any]] = {
    "github": {
        "name": "GitHub", "icon": "🐙",
        "desc": "Depo işlemleri, PR, issue — Personal Access Token ile.",
        "guide": [
            "github.com → Settings → Developer settings → Personal access tokens",
            "Fine-grained token üret; repo yetkileri ver (contents: read/write)",
            "Token'ı aşağıya yapıştır → Kaydet → Bağlantıyı test et",
        ],
        "fields": [
            {"key": "token", "label": "Personal Access Token",
             "secret": True, "required": True,
             "placeholder": "github_pat_… veya ghp_…"},
            {"key": "username", "label": "Kullanıcı adı (opsiyonel)"},
        ],
        "verify": _verify_github,
    },
    "gmail": {
        "name": "Gmail", "icon": "✉️",
        "desc": "E-posta okuma/gönderme — uygulama şifresi (2FA gerekir).",
        "guide": [
            "Google Hesabı → Güvenlik → 2 Adımlı Doğrulama açık olmalı",
            "myaccount.google.com/apppasswords → 'Uygulama şifresi' üret",
            "16 haneli şifreyi (boşluklu) aşağıya yapıştır",
        ],
        "fields": [
            {"key": "email", "label": "E-posta adresi", "required": True,
             "placeholder": "sen@gmail.com"},
            {"key": "app_password", "label": "Uygulama şifresi",
             "secret": True, "required": True,
             "placeholder": "xxxx xxxx xxxx xxxx"},
        ],
        "verify": _verify_gmail,
    },
    "openai": {
        "name": "OpenAI", "icon": "🤖",
        "desc": "GPT modellerine API erişimi — api.openai.com anahtarı.",
        "guide": [
            "platform.openai.com → API keys → Create new secret key",
            "Anahtarı aşağıya yapıştır → Kaydet → Bağlantıyı test et",
        ],
        "fields": [
            {"key": "api_key", "label": "API Key", "secret": True,
             "required": True, "placeholder": "sk-…"},
            {"key": "org", "label": "Organization (opsiyonel)"},
        ],
        "verify": _verify_openai,
    },
    "anthropic": {
        "name": "Anthropic", "icon": "🅰️",
        "desc": "Claude API erişimi — console.anthropic.com anahtarı.",
        "guide": [
            "console.anthropic.com → API Keys → Create Key",
            "Anahtarı aşağıya yapıştır → Kaydet → Bağlantıyı test et",
        ],
        "fields": [
            {"key": "api_key", "label": "API Key", "secret": True,
             "required": True, "placeholder": "sk-ant-…"},
        ],
        "verify": _verify_anthropic,
    },
    # OAuth akışıyla (core/oauth.py) bağlanan servisler — kartları
    # Hesap Bağla bölümünde yaşar; buradaki girdiler depo + verify için.
    "google": {
        "name": "Google", "icon": "🔵", "oauth": True,
        "desc": "Gmail + YouTube + profil — OAuth onayı ile bağlanır.",
        "guide": ["Hesap Bağla → Google kartından 'Hesap bağla'"],
        "fields": [
            {"key": "access_token", "label": "Access Token",
             "secret": True, "required": True},
        ],
        "verify": _verify_oauth(
            "https://openidconnect.googleapis.com/v1/userinfo"),
    },
    "x": {
        "name": "X (Twitter)", "icon": "𝕏", "oauth": True,
        "desc": "Tweet okuma/yazma — OAuth 2.0 ile bağlanır.",
        "guide": ["Hesap Bağla → X kartından 'Hesap bağla'"],
        "fields": [
            {"key": "access_token", "label": "Access Token",
             "secret": True, "required": True},
        ],
        "verify": _verify_oauth("https://api.x.com/2/users/me",
                                detail=" (@X)"),
    },
    "facebook": {
        "name": "Facebook", "icon": "🔷", "oauth": True,
        "desc": "Sayfa profili — Meta OAuth ile bağlanır.",
        "guide": ["Hesap Bağla → Facebook kartından 'Hesap bağla'"],
        "fields": [
            {"key": "access_token", "label": "Access Token",
             "secret": True, "required": True},
        ],
        "verify": _verify_oauth(
            "https://graph.facebook.com/v21.0/me?fields=id,name",
            detail=" (Facebook)"),
    },
}


class ConnectionStore:
    """Servis başına tek hesap kaydı — CredentialStore ile aynı desen."""

    def __init__(self, directory: str | Path | None = None) -> None:
        self.dir = Path(directory) if directory else _DEFAULT_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self._file = self.dir / "connections.json"
        self._lock = threading.Lock()

    # Gizli alanlar diskte DPAPI ile şifrelenir (botbridge ile aynı
    # koruma); _read/_write sınırında uygulanır, bellek içi değerler
    # her zaman düz metindir. Entropi depoya özeldir.
    _SECRET_SUFFIXES = ("token", "secret", "key", "password")
    _DPAPI_ENTROPY = b"marjio-connections-v1"

    @classmethod
    def _is_secret_key(cls, key: str) -> bool:
        return str(key).lower().endswith(cls._SECRET_SUFFIXES)

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                out = {k: v for k, v in raw.items()
                       if isinstance(v, dict)}
                for acc in out.values():
                    for k, v in acc.items():
                        if self._is_secret_key(k) and isinstance(v, str):
                            from marjio.core import dpapi  # noqa: PLC0415
                            acc[k] = dpapi.unprotect(
                                v, entropy=self._DPAPI_ENTROPY)
                return out
        except (OSError, ValueError):
            pass
        return {}

    def _write(self, data: dict[str, dict[str, Any]]) -> None:
        from marjio.core import dpapi  # noqa: PLC0415
        disk = {}
        for svc, acc in data.items():
            disk[svc] = {
                k: (dpapi.protect(v, entropy=self._DPAPI_ENTROPY)
                    if self._is_secret_key(k) and isinstance(v, str)
                    else v)
                for k, v in acc.items()}
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps(disk, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self._file)
        try:
            os.chmod(self._file, 0o600)
        except OSError:
            pass

    def get(self, service: str) -> dict[str, Any] | None:
        return self._read().get(service)

    def save(self, service: str, **fields: Any) -> dict[str, Any]:
        if service not in SERVICES:
            raise ValueError(f"Bilinmeyen servis: {service}")
        with self._lock:
            data = self._read()
            cur = data.get(service) or {}
            cur.update({k: v for k, v in fields.items() if v is not None})
            cur["updated_at"] = time.time()
            data[service] = cur
            self._write(data)
            return dict(cur)

    def remove(self, service: str) -> bool:
        with self._lock:
            data = self._read()
            if service not in data:
                return False
            del data[service]
            self._write(data)
            return True

    def configured(self, service: str) -> bool:
        acc = self.get(service)
        if not acc:
            return False
        spec = SERVICES.get(service) or {}
        return all(str(acc.get(f["key"]) or "").strip()
                   for f in spec.get("fields", []) if f.get("required"))

    def public_view(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for s, acc in self._read().items():
            out[s] = {k: v for k, v in acc.items()
                      if not k.lower().endswith(
                          ("token", "secret", "key", "password"))}
        return out

    # -- doğrulama ---------------------------------------------------------

    def verify(self, service: str) -> tuple[bool, str]:
        spec = SERVICES.get(service)
        if not spec:
            return False, f"Bilinmeyen servis: {service}"
        acc = self.get(service) or {}
        fn: Callable[[dict[str, str]], tuple[bool, str]] = spec["verify"]
        fields = {f["key"]: str(acc.get(f["key"]) or "")
                  for f in spec.get("fields", [])}
        try:
            return fn(fields)
        except Exception as e:  # noqa: BLE001
            return False, str(e)[:160]
