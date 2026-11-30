"""OAuth2 hesap bağlama — tarayıcıda onay akışı, token deposu.

Klasik "kullanıcı adı + uygulama şifresi" yerine: kullanıcı
sağlayıcının kendi giriş sayfasında oturum açar, Marjio yalnızca
yetkilendirilmiş token'ları alır. İki akış desteklenir:

- ``code`` (auth-code + PKCE): Google, X, Meta/Instagram, TikTok —
  ``/api/oauth/{p}/start`` authorize URL'si üretir, sağlayıcı
  ``/api/oauth/callback``'e ``code``+``state`` döner.
- ``device`` (cihaz akışı): GitHub — kullanıcı kısa kodu
  github.com/login/device sayfasına girer; istemci poll ile token
  alır. Client secret gerekmez.

Geliştirici kimlikleri (client_id/secret) sağlayıcı başına
``data/oauth_apps.json``'da DPAPI ile saklanır — her sağlayıcının
kendi konsolundan bir kez oluşturulması gerekir (kullanıcı verisi,
uygulamaya gömülemez). Erişim token'ları ``ConnectionStore``
(connections.json, DPAPI) veya sosyal ``CredentialStore``'a yazılır.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
APPS_FILE = DATA / "oauth_apps.json"
PENDING_FILE = DATA / "oauth_pending.json"
# Ürün sahibinin kayıtlı OAuth app'leri — pakete gömülü varsayılan.
# data/oauth_apps.json kullanıcı makinesinde bunu ezer; boş/eksik
# değerler varsayılana düşer. Böylece "Claude'daki Google ile
# bağlan" deneyimi mümkün olur: app sahibi konsolda bir kez app
# açar, client_id/secret'i bu dosyaya yazar, sonrasında kullanıcı
# hiçbir kurulum görmeden tek tıkla bağlanır.
_DEFAULTS_FILE = Path(__file__).with_name("oauth_apps.default.json")
_PENDING_TTL = 600.0          # 10 dk — onay akışı zaman aşımı
_DPAPI_ENTROPY = b"marjio-oauth-apps-v1"

_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# Sağlayıcı kayıt defteri
# ---------------------------------------------------------------------------

# scope'lar TR açıklamayla UI'da gösterilir; izin listesi sağlayıcının
# onay ekranında da görünür — iki taraf da şeffaf.
PROVIDERS: dict[str, dict[str, Any]] = {
    "google": {
        "name": "Google", "icon": "🔵", "flow": "code",
        "desc": "Gmail (okuma/gönderme) + YouTube (yükleme/okuma) + "
                "profil — tek Google onayı.",
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "userinfo": "https://openidconnect.googleapis.com/v1/userinfo",
        "scopes": [
            "openid", "email", "profile",
            "https://www.googleapis.com/auth/gmail.modify",
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.readonly",
        ],
        "scope_tr": [
            "Profil bilgileri (ad, e-posta)",
            "Gmail: e-postalarını oku ve gönder",
            "YouTube: video yükle ve kanalını yönet",
        ],
        "guide": [
            "console.cloud.google.com → Proje oluştur → APIs & Services",
            "'Gmail API' ve 'YouTube Data API v3' → Enable",
            "Credentials → Create OAuth client ID → 'Masaüstü uygulaması'",
            "client_id + client_secret'i aşağıya yapıştır",
        ],
        "extra_auth": {"access_type": "offline", "prompt": "consent"},
    },
    "github": {
        "name": "GitHub", "icon": "🐙", "flow": "device",
        "desc": "Depo, PR ve issue işlemleri — tarayıcıda kod onayı.",
        "device_code": "https://github.com/login/device/code",
        "token": "https://github.com/login/oauth/access_token",
        "userinfo": "https://api.github.com/user",
        "scopes": ["repo", "read:user"],
        "scope_tr": [
            "Depo okuma/yazma (private dahil)",
            "PR ve issue yönetimi",
            "Profil bilgisi",
        ],
        "guide": [
            "EN KOLAY: GitHub CLI (`gh auth login`) kuruluysa 'Hesap "
            "bağla' tek tıkla bağlanır — app kaydı gerekmez",
            "Alternatif: github.com → Settings → Developer settings → "
            "OAuth Apps → 'New OAuth App' → Client ID'yi aşağıya yapıştır "
            "(secret gerekmez)",
        ],
    },
    "x": {
        "name": "X (Twitter)", "icon": "𝕏", "flow": "code",
        "desc": "Tweet okuma/yazma ve profil — X Developer Portal uygulaması.",
        "authorize": "https://x.com/i/oauth2/authorize",
        "token": "https://api.x.com/2/oauth2/token",
        "userinfo": "https://api.x.com/2/users/me",
        "scopes": ["tweet.read", "tweet.write", "users.read",
                   "offline.access"],
        "scope_tr": [
            "Tweetleri oku ve paylaş",
            "Profil bilgisi",
            "Uzun ömürlü erişim (refresh token)",
        ],
        "guide": [
            "developer.x.com → Projects & Apps → App oluştur",
            "User authentication settings → OAuth 2.0 → Web App",
            "Callback: http://127.0.0.1:8765/api/oauth/callback",
            "client_id (+ istersen secret) aşağıya",
        ],
    },
    "facebook": {
        "name": "Facebook", "icon": "🔷", "flow": "code",
        "desc": "Sayfa profili ve temel hesap erişimi — Meta for Developers.",
        "authorize": "https://www.facebook.com/v21.0/dialog/oauth",
        "token": "https://graph.facebook.com/v21.0/oauth/access_token",
        "userinfo": "https://graph.facebook.com/v21.0/me?fields=id,name",
        "scopes": ["public_profile", "pages_show_list"],
        "scope_tr": [
            "Herkese açık profil bilgisi",
            "Yönetilen sayfaların listesi",
        ],
        "guide": [
            "developers.facebook.com → My Apps → Create App",
            "Facebook Login ürünü ekle → Valid OAuth Redirect URIs:",
            "http://127.0.0.1:8765/api/oauth/callback",
            "App ID + App Secret aşağıya",
        ],
        "extra_auth": {"auth_type": "rerequest"},
    },
    "instagram": {
        "name": "Instagram", "icon": "📸", "flow": "code",
        "desc": "Business/Creator hesap paylaşımı — Instagram API with "
                "Instagram Login.",
        "authorize": "https://www.instagram.com/oauth/authorize",
        "token": "https://api.instagram.com/oauth/access_token",
        "userinfo": ("https://graph.instagram.com/v21.0/me"
                     "?fields=id,username,name"),
        "long_lived": ("https://graph.instagram.com/access_token"
                       "?grant_type=ig_exchange_token"),
        "scopes": ["instagram_business_basic",
                   "instagram_business_content_publish"],
        "scope_tr": [
            "Profil bilgisi (kullanıcı adı)",
            "Gönderi paylaşımı (Business/Creator hesap gerekir)",
        ],
        "guide": [
            "developers.facebook.com → App oluştur → 'Instagram' ürünü",
            "Instagram API with Instagram Login → Business login settings",
            "Redirect URI: http://127.0.0.1:8765/api/oauth/callback",
            "App ID + App Secret aşağıya",
        ],
    },
    "tiktok": {
        "name": "TikTok", "icon": "🎵", "flow": "code",
        "desc": "Video yükleme ve profil — TikTok for Developers.",
        "authorize": "https://www.tiktok.com/v2/auth/authorize/",
        "token": "https://open.tiktokapis.com/v2/oauth/token/",
        "userinfo": ("https://open.tiktokapis.com/v2/user/info/"
                     "?fields=open_id,union_id,display_name,avatar_url"),
        "scopes": ["user.info.basic", "video.upload",
                   "video.publish"],
        "scope_tr": [
            "Profil bilgisi (kullanıcı adı)",
            "Video yükleme/paylaşım",
        ],
        "guide": [
            "developers.tiktok.com → Manage apps → Create app",
            "Login Kit + Content Posting API ürünlerini ekle",
            "Redirect URI: http://127.0.0.1:8765/api/oauth/callback",
            "Client key + Client secret aşağıya",
        ],
    },
}

# Bağlantı sonrası hesabın yazılacağı hedef:
#   ("connections", "google")  → ConnectionStore servisi
#   ("social", "youtube")      → sosyal CredentialStore platformu
STORE_MAP: dict[str, list[tuple[str, str]]] = {
    "google": [("connections", "google"), ("social", "youtube")],
    "github": [("connections", "github")],
    "x": [("connections", "x")],
    "facebook": [("connections", "facebook")],
    "instagram": [("social", "instagram")],
    "tiktok": [("social", "tiktok")],
}


# ---------------------------------------------------------------------------
# Geliştirici kimlikleri (client_id/secret) — DPAPI korumalı
# ---------------------------------------------------------------------------

def _apps_read() -> dict[str, dict[str, str]]:
    try:
        raw = json.loads(APPS_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            out = {}
            for p, acc in raw.items():
                if not isinstance(acc, dict):
                    continue
                out[p] = {}
                for k, v in acc.items():
                    if k == "client_secret" and isinstance(v, str):
                        try:
                            from marjio.core import dpapi  # noqa: PLC0415
                            v = dpapi.unprotect(v, entropy=_DPAPI_ENTROPY)
                        except Exception:  # noqa: BLE001
                            pass
                    out[p][k] = str(v)
            return out
    except (OSError, ValueError):
        pass
    return {}


def _apps_write(data: dict[str, dict[str, str]]) -> None:
    from marjio.core import dpapi  # noqa: PLC0415
    disk = {}
    for p, acc in data.items():
        disk[p] = {k: (dpapi.protect(v, entropy=_DPAPI_ENTROPY)
                       if k == "client_secret" and v else v)
                   for k, v in acc.items()}
    APPS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = APPS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(disk, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(APPS_FILE)
    try:
        os.chmod(APPS_FILE, 0o600)
    except OSError:
        pass


def _default_apps() -> dict[str, dict[str, str]]:
    """Pakete gömülü varsayılan app kimlikleri (düz metin — secret
    içerebilir; dosya sahibi repo'ya koyma kararını verir)."""
    try:
        raw = json.loads(_DEFAULTS_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {p: {k: str(v) for k, v in a.items()
                        if isinstance(a, dict) and v}
                    for p, a in raw.items() if isinstance(a, dict)}
    except (OSError, ValueError):
        pass
    return {}


def app_creds(provider: str) -> dict[str, str]:
    """Sağlayıcının OAuth app kimlik bilgileri.

    Önce makineye özel data/oauth_apps.json, sonra pakete gömülü
    oauth_apps.default.json — alan alan birleştirilir (kullanıcı
    yalnızca secret'ı ezebilir, client_id'yi değiştirebilir)."""
    creds = dict(_default_apps().get(provider) or {})
    creds.update({k: v for k, v in
                  (_apps_read().get(provider) or {}).items() if v})
    return creds


def save_app_creds(provider: str, client_id: str,
                   client_secret: str = "") -> dict[str, str]:
    if provider not in PROVIDERS:
        raise ValueError(f"Bilinmeyen sağlayıcı: {provider}")
    if not (client_id or "").strip():
        raise ValueError("client_id gerekli")
    with _LOCK:
        data = _apps_read()
        data[provider] = {"client_id": client_id.strip(),
                          "client_secret": (client_secret or "").strip()}
        _apps_write(data)
    return {"client_id": client_id.strip(),
            "has_secret": bool((client_secret or "").strip())}


def remove_app_creds(provider: str) -> bool:
    with _LOCK:
        data = _apps_read()
        if provider not in data:
            return False
        del data[provider]
        _apps_write(data)
        return True


def app_ready(provider: str) -> bool:
    return bool(app_creds(provider).get("client_id"))


# ---------------------------------------------------------------------------
# Bekleyen akışlar (state → provider + PKCE verifier)
# ---------------------------------------------------------------------------

def _pending_read() -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            now = time.time()
            return {s: v for s, v in raw.items()
                    if isinstance(v, dict)
                    and now - float(v.get("created") or 0) < _PENDING_TTL}
    except (OSError, ValueError):
        pass
    return {}


def _pending_write(data: dict[str, dict[str, Any]]) -> None:
    PENDING_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PENDING_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(PENDING_FILE)


def _pkce() -> tuple[str, str]:
    """(verifier, challenge) — S256."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def begin_flow(provider: str, redirect_uri: str) -> dict[str, Any]:
    """Auth-code akışını başlatır: {auth_url, state} döner."""
    spec = PROVIDERS.get(provider)
    if not spec:
        raise ValueError(f"Bilinmeyen sağlayıcı: {provider}")
    if spec["flow"] != "code":
        raise ValueError(f"{provider} cihaz akışı kullanır — start_device")
    creds = app_creds(provider)
    if not creds.get("client_id"):
        raise ValueError(f"{provider} için önce OAuth app kimliği "
                         "gerekli (client_id)")
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(24)
    with _LOCK:
        pend = _pending_read()
        # tek seferde birkaç akış olabilir ama şişmesin
        if len(pend) > 20:
            pend = dict(sorted(pend.items(),
                               key=lambda kv: kv[1].get("created") or 0,
                               reverse=True)[:20])
        pend[state] = {"provider": provider, "verifier": verifier,
                       "redirect_uri": redirect_uri,
                       "created": time.time()}
        _pending_write(pend)
    q = {
        "client_id": creds["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(spec["scopes"]),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    q.update(spec.get("extra_auth") or {})
    url = spec["authorize"] + "?" + urllib.parse.urlencode(q)
    return {"auth_url": url, "state": state, "provider": provider}


def _gh_cli_account() -> dict[str, Any] | None:
    """gh CLI kurulu + authenticated ise token'ı doğrudan al.

    GitHub'da OAuth app kaydı yerine kullanıcının zaten sahip olduğu
    `gh auth login` oturumu kullanılabilir — app kaydı gerektirmez."""
    try:
        import subprocess  # noqa: PLC0415
        tok = subprocess.run(["gh", "auth", "token"], capture_output=True,
                             text=True, timeout=10).stdout.strip()
        if not tok:
            return None
        r = subprocess.run(["gh", "api", "user"], capture_output=True,
                           text=True, timeout=15)
        try:
            info = json.loads(r.stdout) if r.returncode == 0 else {}
        except ValueError:
            info = {}
    except Exception:  # noqa: BLE001 — gh yoksa None
        return None
    return {"access_token": tok, "scope": "repo read:user",
            "expires_in": 0, "_info": info}


def begin_device(provider: str) -> dict[str, Any]:
    """GitHub cihaz akışı — {device_code, user_code, verify_url, interval}.

    gh CLI zaten girişliyse app kaydına bile gerek kalmadan anında
    bağlanır: {"status": "connected", "account": ...} döner."""
    spec = PROVIDERS.get(provider)
    if not spec or spec["flow"] != "device":
        raise ValueError(f"{provider} cihaz akışı kullanmıyor")
    if provider == "github":
        cli = _gh_cli_account()
        if cli:
            info = cli.pop("_info") or {}
            return {"status": "connected", "provider": provider,
                    **_store_account(provider, cli, info, {})}
    creds = app_creds(provider)
    if not creds.get("client_id"):
        raise ValueError(f"{provider} için önce OAuth app kimliği "
                         "gerekli (client_id)")
    body = urllib.parse.urlencode({
        "client_id": creds["client_id"],
        "scope": " ".join(spec["scopes"]),
    }).encode()
    req = urllib.request.Request(spec["device_code"], data=body,
                                 headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise ValueError(f"Cihaz kodu alınamadı: HTTP {e.code}")
    state = secrets.token_urlsafe(24)
    with _LOCK:
        pend = _pending_read()
        pend[state] = {"provider": provider,
                       "device_code": d["device_code"],
                       "interval": int(d.get("interval") or 5),
                       "created": time.time()}
        _pending_write(pend)
    return {"state": state, "user_code": d.get("user_code"),
            "verify_url": d.get("verification_uri"),
            "interval": int(d.get("interval") or 5),
            "expires_in": int(d.get("expires_in") or 900),
            "provider": provider}


def _token_request(url: str, fields: dict[str, str]) -> dict[str, Any]:
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(
        url, data=body,
        headers={"Accept": "application/json",
                 "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def _userinfo(url: str, token: str) -> dict[str, Any]:
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}",
                      "Accept": "application/json",
                      "User-Agent": "Marjio/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def _pop_pending(state: str) -> dict[str, Any] | None:
    with _LOCK:
        pend = _pending_read()
        item = pend.pop(state, None)
        _pending_write(pend)
        return item


def complete_code_flow(state: str, code: str) -> dict[str, Any]:
    """Callback'teki code+state'i token'a çevirir, hesabı saklar."""
    item = _pop_pending(state)
    if not item:
        raise ValueError("Geçersiz veya süresi dolmuş state")
    provider = item["provider"]
    spec = PROVIDERS[provider]
    creds = app_creds(provider)
    fields = {
        "client_id": creds["client_id"],
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": item["redirect_uri"],
        "code_verifier": item["verifier"],
    }
    if creds.get("client_secret"):
        fields["client_secret"] = creds["client_secret"]
    tok = _token_request(spec["token"], fields)
    if "error" in tok:
        raise ValueError(f"Token alınamadı: {tok.get('error')}")
    if not tok.get("access_token"):
        raise ValueError("Sağlayıcı access_token döndürmedi")
    access = tok.get("access_token") or ""
    info: dict[str, Any] = {}
    try:
        info = _userinfo(spec["userinfo"], access)
    except Exception:  # noqa: BLE001 — userinfo ikincil
        info = {}
    return _store_account(provider, tok, info, creds)


def poll_device_flow(state: str) -> dict[str, Any]:
    """Cihaz akışı durum sorgusu: pending | connected | slow_down | expired."""
    with _LOCK:
        pend = _pending_read()
        item = pend.get(state)
    if not item:
        return {"status": "expired"}
    provider = item["provider"]
    spec = PROVIDERS[provider]
    creds = app_creds(provider)
    fields = {"client_id": creds["client_id"],
              "device_code": item["device_code"],
              "grant_type": "urn:ietf:params:oauth:grant-type:device_code"}
    try:
        tok = _token_request(spec["token"], fields)
    except urllib.error.HTTPError as e:
        try:
            tok = json.loads(e.read().decode())
        except Exception:  # noqa: BLE001
            tok = {"error": f"HTTP {e.code}"}
    err = tok.get("error") if isinstance(tok, dict) else None
    if err:
        if err == "authorization_pending":
            return {"status": "pending"}
        if err == "slow_down":
            item["interval"] = int(item.get("interval") or 5) + 5
            with _LOCK:
                pend = _pending_read()
                pend[state] = item
                _pending_write(pend)
            return {"status": "pending", "slow_down": True}
        if err in ("expired_token", "access_denied"):
            _pop_pending(state)
            return {"status": "expired" if err == "expired_token"
                    else "denied"}
        return {"status": "error", "detail": str(err)[:120]}
    if not tok.get("access_token"):
        _pop_pending(state)
        return {"status": "error", "detail": "access_token yok"}
    access = tok.get("access_token") or ""
    info: dict[str, Any] = {}
    try:
        info = _userinfo(spec["userinfo"], access)
    except Exception:  # noqa: BLE001
        info = {}
    _pop_pending(state)
    return {"status": "connected",
            **_store_account(provider, tok, info, creds)}


# ---------------------------------------------------------------------------
# Hesap kaydı — token'lar DPAPI'li depolara yazılır
# ---------------------------------------------------------------------------

def _store_account(provider: str, tok: dict[str, Any],
                   info: dict[str, Any],
                   creds: dict[str, str]) -> dict[str, Any]:
    """Token + kullanıcı bilgisini ilgili depolara yazar."""
    now = time.time()
    expires_in = int(tok.get("expires_in") or 0)
    expires_at = (now + expires_in - 60) if expires_in else 0
    access = tok.get("access_token") or ""
    refresh = tok.get("refresh_token") or ""
    scope = tok.get("scope") or ""

    # Instagram: kısa ömürlü token → uzun ömürlüye çevir
    if provider == "instagram" and access and creds.get("client_secret"):
        try:
            lt = _token_request(
                "https://graph.instagram.com/access_token",
                {"grant_type": "ig_exchange_token",
                 "client_secret": creds["client_secret"],
                 "access_token": access})
            if lt.get("access_token"):
                access = lt["access_token"]
        except Exception:  # noqa: BLE001
            pass
    # Meta (facebook): kısa → uzun ömürlü sayfa token'ı
    if provider == "facebook" and access and creds.get("client_secret"):
        try:
            lt = _token_request(
                "https://graph.facebook.com/v21.0/oauth/access_token",
                {"grant_type": "fb_exchange_token",
                 "client_id": creds["client_id"],
                 "client_secret": creds["client_secret"],
                 "fb_exchange_token": access})
            if lt.get("access_token"):
                access = lt["access_token"]
        except Exception:  # noqa: BLE001
            pass

    account = {
        "display_name": (info.get("name") or info.get("display_name")
                         or info.get("username") or info.get("login")
                         or ""),
        "account_id": (str(info.get("id") or info.get("open_id")
                           or info.get("sub") or "")),
        "email": str(info.get("email") or ""),
        "connected_at": now,
        "scope": scope,
    }

    from marjio.core.connections import ConnectionStore  # noqa: PLC0415
    from marjio.core.social.credentials import CredentialStore  # noqa: PLC0415
    conn = ConnectionStore()
    social = CredentialStore()

    for kind, name in STORE_MAP.get(provider, []):
        store = conn if kind == "connections" else social
        if provider == "google":
            if name == "google":
                store.save(name, access_token=access,
                           refresh_token=refresh or None,
                           expires_at=expires_at or None,
                           **{k: v for k, v in account.items()
                              if v and k != "scope"})
            elif name == "youtube":
                # YouTube Data API v3 aynı Google refresh token'ını
                # kullanır — sosyal yayın hattı hazır olur.
                store.save(name, access_token=access or None,
                           refresh_token=refresh or None,
                           client_id=creds.get("client_id") or None,
                           client_secret=creds.get("client_secret") or None,
                           expires_at=expires_at or None,
                           google_email=account.get("email") or None)
        elif provider == "github":
            store.save(name, token=access,
                       username=account.get("display_name") or None,
                       scope=scope or None)
        elif provider == "x":
            store.save(name, access_token=access or None,
                       refresh_token=refresh or None,
                       expires_at=expires_at or None,
                       username=account.get("display_name") or None,
                       user_id=account.get("account_id") or None)
        elif provider == "facebook":
            store.save(name, access_token=access or None,
                       user_id=account.get("account_id") or None,
                       name=account.get("display_name") or None)
        elif provider == "instagram":
            store.save(name, access_token=access or None,
                       ig_user_id=account.get("account_id") or None,
                       username=account.get("display_name") or None)
        elif provider == "tiktok":
            d = info.get("data") or {}
            user = d.get("user") or {}
            store.save(name, access_token=access or None,
                       refresh_token=refresh or None,
                       open_id=account.get("account_id")
                       or user.get("open_id") or None,
                       username=user.get("display_name")
                       or account.get("display_name") or None,
                       avatar_url=user.get("avatar_url") or None,
                       expires_in=expires_in or None)

    return {"ok": True, "provider": provider,
            "account": account.get("display_name") or account.get("email")
            or account.get("account_id") or "bağlı"}


def disconnect(provider: str) -> bool:
    """Sağlayıcının tüm token kayıtlarını siler (app kimliği kalır)."""
    ok = False
    from marjio.core.connections import ConnectionStore  # noqa: PLC0415
    from marjio.core.social.credentials import CredentialStore  # noqa: PLC0415
    conn = ConnectionStore()
    social = CredentialStore()
    for kind, name in STORE_MAP.get(provider, []):
        store = conn if kind == "connections" else social
        if store.remove(name):
            ok = True
    return ok


def connected(provider: str) -> dict[str, Any] | None:
    """Hesap bağlıysa public (tokensuz) özet, değilse None."""
    from marjio.core.connections import ConnectionStore  # noqa: PLC0415
    from marjio.core.social.credentials import CredentialStore  # noqa: PLC0415
    conn = ConnectionStore().public_view()
    social = CredentialStore().public_view()
    for kind, name in STORE_MAP.get(provider, []):
        acc = (conn if kind == "connections" else social).get(name)
        if acc:
            return {"service": name, **acc}
    return None


def refresh(provider: str) -> dict[str, Any]:
    """Refresh token ile access token yeniler."""
    from marjio.core.connections import ConnectionStore  # noqa: PLC0415
    from marjio.core.social.credentials import CredentialStore  # noqa: PLC0415
    spec = PROVIDERS.get(provider)
    if not spec:
        raise ValueError(f"Bilinmeyen sağlayıcı: {provider}")
    creds = app_creds(provider)
    # refresh token'ın yaşadığı depo
    refresh_tok, access_field = "", "access_token"
    for kind, name in STORE_MAP.get(provider, []):
        store = (ConnectionStore() if kind == "connections"
                 else CredentialStore())
        acc = store.get(name) or {}
        if acc.get("refresh_token"):
            refresh_tok = str(acc["refresh_token"])
            break
    if not refresh_tok:
        raise ValueError("Kayıtlı refresh token yok — yeniden bağlan")
    fields = {"client_id": creds["client_id"],
              "refresh_token": refresh_tok,
              "grant_type": "refresh_token"}
    if creds.get("client_secret"):
        fields["client_secret"] = creds["client_secret"]
    tok = _token_request(spec["token"], fields)
    if "error" in tok:
        raise ValueError(f"Yenileme başarısız: {tok.get('error')}")
    access = tok.get("access_token") or ""
    expires_in = int(tok.get("expires_in") or 0)
    expires_at = time.time() + expires_in - 60 if expires_in else 0
    new_refresh = tok.get("refresh_token") or refresh_tok
    for kind, name in STORE_MAP.get(provider, []):
        store = (ConnectionStore() if kind == "connections"
                 else CredentialStore())
        acc = store.get(name) or {}
        if acc.get("access_token") or name in ("github", "x", "facebook",
                                               "google", "youtube"):
            kw = {"access_token": access or None,
                  "refresh_token": new_refresh or None,
                  "expires_at": expires_at or None}
            if name == "github":
                kw = {"token": access or None}
            store.save(name, **kw)
    return {"ok": True, "provider": provider,
            "expires_in": expires_in}


def providers_public() -> list[dict[str, Any]]:
    """UI için sağlayıcı listesi — token'sız, app-ready + connected."""
    out = []
    for pid, spec in PROVIDERS.items():
        creds = app_creds(pid)
        acct = connected(pid)
        out.append({
            "id": pid, "name": spec["name"], "icon": spec["icon"],
            "flow": spec["flow"], "desc": spec["desc"],
            "scope_tr": spec.get("scope_tr") or [],
            "guide": spec.get("guide") or [],
            "app_ready": bool(creds.get("client_id")),
            "has_secret": bool(creds.get("client_secret")),
            "connected": acct,
        })
    return out


# ---------------------------------------------------------------------------
# Yasal metin — onay ekranında kullanıcıya gösterilir (KVKK/GDPR)
# ---------------------------------------------------------------------------

CONSENT_TEXT = """\
Bu bağlantı için sağlayıcının kendi onay sayfasına yönlendirileceksin.

Erişim kapsamı:
{scopes}

Veri ve hakların:
• Marjio bu yetkileri YALNIZCA senin hesabın adına işlem yapmak için
  kullanır; verilerin üçüncü taraflarla paylaşılmaz.
• Erişim anahtarların bu bilgisayarda DPAPI ile şifrelenmiş saklanır
  (data/ klasörü); hiçbir yere gönderilmez.
• Dilediğin zaman Ayarlar → Hesap Bağlantıları'ndan bağlantıyı
  kaldırabilirsin; token'lar anında silinir.
• Verilerinin kopyasını veya silinmesini sağlayıcının kendi hesap
  ayarlarından (KVKK/GDPR hakların) talep edebilirsin; Marjio tarafında
  tutulan tüm bağlantı verisi tek ekrandan silinebilir.
• Her sağlayıcının kendi kullanım koşulları ve gizlilik politikası
  geçerlidir; onay sayfasında kapsamı tekrar görebilirsin.
"""
