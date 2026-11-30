"""Gmail API istemcisi — Google OAuth token'larıyla okuma/gönderme.

`connections` deposundaki `google` kaydı (Hesap Bağla akışı) üzerinden
`access_token`/`refresh_token` alır; süresi dolmuşsa oauth token
endpoint'inden yeniler ve depoya geri yazar. Gmail API çağrıları
gmail.googleapis.com üzerinden REST ile yapılır (ek bağımlılık yok).

Kullanım: `core/connections.py` → `ConnectionStore("google")` kaydı.
Token'lar DPAPI ile şifreli saklanır; bu modül ham token'ı asla
log'a/journal'a yazmaz.
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from email.mime.text import MIMEText

from marjio.core import oauth as _oauth

_TOKEN_URL = "https://oauth2.googleapis.com/token"
_API = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailError(Exception):
    """Gmail API hatası — kullanıcıya gösterilebilir Türkçe mesaj."""


def _google_record() -> dict | None:
    try:
        from marjio.core.connections import ConnectionStore
        acc = ConnectionStore().get("google")
    except Exception:
        return None
    return acc if isinstance(acc, dict) and acc.get("account_id") else None


def is_connected() -> bool:
    return _google_record() is not None


def _save_token(acc: dict, access_token: str, expires_in: int) -> None:
    acc["access_token"] = access_token
    acc["expires_at"] = time.time() + int(expires_in)
    try:
        from marjio.core.connections import ConnectionStore
        ConnectionStore().set("google", acc)
    except Exception:
        pass


def access_token() -> str:
    """Geçerli access_token döndürür; gerekirse refresh eder.

    Raises GmailError — hesap bağlı değilse veya yenileme başarısızsa.
    """
    acc = _google_record()
    if not acc:
        raise GmailError(
            "Google hesabı bağlı değil — Ayarlar → Hesap Bağla'dan "
            "Google'u bağla.")
    exp = float(acc.get("expires_at") or 0)
    tok = acc.get("access_token") or ""
    if tok and exp > time.time() + 60:
        return tok
    rt = acc.get("refresh_token") or ""
    if not rt:
        raise GmailError(
            "Google oturumu süresi dolmuş ve yenileme anahtarı yok — "
            "Ayarlar → Hesap Bağla'dan Google'u yeniden bağla.")
    creds = _oauth.app_creds("google")
    body = urllib.parse.urlencode({
        "client_id": creds.get("client_id") or "",
        "client_secret": creds.get("client_secret") or "",
        "refresh_token": rt,
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request(_TOKEN_URL, data=body,
                                 headers={"Content-Type":
                                          "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode())
    except Exception as e:
        raise GmailError(
            f"Google token yenilenemedi ({e}) — Google'u yeniden bağla.")
    new_tok = data.get("access_token") or ""
    if not new_tok:
        raise GmailError("Google token yenileme yanıtı boş.")
    _save_token(acc, new_tok, int(data.get("expires_in") or 3600))
    return new_tok


def _api(method: str, path: str, body: dict | None = None,
         *, timeout: int = 30) -> dict | list:
    tok = access_token()
    url = f"{_API}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Authorization": f"Bearer {tok}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.loads(e.read().decode()).get(
                "error", {}).get("message", "")
        except Exception:
            pass
        raise GmailError(f"Gmail API {e.code}: {detail or e.reason}")
    except Exception as e:
        raise GmailError(f"Gmail API hatası: {e}")
    return json.loads(raw) if raw else {}


def _header(msg: dict, name: str) -> str:
    for h in msg.get("payload", {}).get("headers", []):
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def _decode_body(payload: dict) -> str:
    """MIME payload'dan düz metin çıkarır (text/plain → text/html fallback)."""
    import re

    def _walk(part: dict):
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime.startswith("text/"):
            yield mime, data
        for sub in part.get("parts", []) or []:
            yield from _walk(sub)

    plain, html = "", ""
    candidates = list(_walk(payload))
    for mime, data in candidates:
        try:
            text = base64.urlsafe_b64decode(
                data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
        except Exception:
            continue
        if mime == "text/plain" and not plain:
            plain = text
        elif mime == "text/html" and not html:
            html = text
    if plain:
        return plain.strip()
    if html:
        body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
        body = re.sub(r"(?s)<[^>]+>", " ", body)
        body = re.sub(r"\s+", " ", body).strip()
        return body[:20000]
    return ""


def list_messages(query: str = "", max_results: int = 10,
                  label_ids: str = "INBOX") -> dict:
    """Mesajları listeler — Gmail arama sözdizimi desteklenir
    (is:unread, from:adres, subject:kavram, newer_than:7d ...)."""
    params = {
        "maxResults": max(1, min(int(max_results or 10), 50)),
        "labelIds": label_ids or "INBOX",
    }
    if query:
        params["q"] = query
    qs = urllib.parse.urlencode(params)
    res = _api("GET", f"/messages?{qs}")
    refs = res.get("messages") or []
    items = []
    for ref in refs[: params["maxResults"]]:
        mid = ref.get("id")
        try:
            meta = _api("GET", f"/messages/{mid}?format=metadata"
                        "&metadataHeaders=From&metadataHeaders=Subject"
                        "&metadataHeaders=Date")
            items.append({
                "id": mid,
                "thread_id": meta.get("threadId", ""),
                "snippet": (meta.get("snippet") or "")[:300],
                "from": _header(meta, "From"),
                "subject": _header(meta, "Subject"),
                "date": _header(meta, "Date"),
            })
        except GmailError:
            items.append({"id": mid})
    return {"count": len(items), "messages": items}


def read_message(message_id: str) -> dict:
    """Tek mesajın başlıklarını + gövde metnini döndürür."""
    mid = (message_id or "").strip()
    if not mid:
        raise GmailError("message_id gerekli.")
    msg = _api("GET", f"/messages/{mid}?format=full")
    body = _decode_body(msg.get("payload") or {})
    return {
        "id": mid,
        "thread_id": msg.get("threadId", ""),
        "from": _header(msg, "From"),
        "to": _header(msg, "To"),
        "subject": _header(msg, "Subject"),
        "date": _header(msg, "Date"),
        "body": body[:20000],
        "truncated": len(body) > 20000,
    }


def send_message(to: str, subject: str, body: str,
                 cc: str = "", bcc: str = "") -> dict:
    """Düz metin e-posta gönderir. Gmail API /messages/send."""
    to = (to or "").strip()
    subject = (subject or "").strip()
    body = (body or "").strip()
    if not to or not subject or not body:
        raise GmailError("to, subject ve body zorunlu.")
    if "@" not in to:
        raise GmailError(f"Geçersiz alıcı adresi: {to!r}")
    msg = MIMEText(body, "plain", "utf-8")
    msg["To"] = to
    msg["Subject"] = subject
    if cc:
        msg["Cc"] = cc
    if bcc:
        msg["Bcc"] = bcc
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    res = _api("POST", "/messages/send", {"raw": raw})
    return {"sent": True, "id": res.get("id", ""),
            "thread_id": res.get("threadId", "")}


def send_raw(subject: str, body: str) -> str:
    """Tek alıcısız ham MIME üretir — testlerde kullanılabilir."""
    msg = MIMEText(body or "", "plain", "utf-8")
    msg["Subject"] = subject or ""
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()
