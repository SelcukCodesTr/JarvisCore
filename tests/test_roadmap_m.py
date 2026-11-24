"""Faz M regresyon testleri — M7 sohbet başlığı + M10 kaynak görseli.

M0–M6/M8–M9 yalnızca arayüz/CSS değişikliği; bunlar `tools/ui_shot.py`
ile ölçülür. Backend'e dokunan M7/M10 için birim + endpoint testleri.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from jarviscore.core.conversations import ConversationStore
from jarviscore.server.app import app
from jarviscore.server.routes import research

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 32


@pytest.fixture
def preview_client(tmp_path, monkeypatch):
    """Ağ ve disk erişimini izole eden TestClient."""
    monkeypatch.setattr(research, "FAVICON_DIR", tmp_path)
    monkeypatch.setattr(research, "_gate_url", lambda url: None)
    calls: list[str] = []

    def fake_download(url: str, timeout: int = 8):
        research._gate_url(url)          # politika kapısı test edilebilir kalsın
        calls.append(url)
        return PNG, "image/png"

    monkeypatch.setattr(research, "_download", fake_download)
    return TestClient(app), calls, tmp_path, monkeypatch


# --------------------------------------------------------------------------
# M7 — ilk kullanıcı mesajından başlık
# --------------------------------------------------------------------------

def test_auto_title_first_sentence_and_markdown():
    assert ConversationStore._auto_title(
        "# Not\n**Merhaba** dünya. İkinci cümle atlanır."
    ) == "Not Merhaba dünya"
    assert ConversationStore._auto_title(
        "```py\nprint('kod')\n```\n\nEkran görüntüsü nasıl alınır?"
    ) == "Ekran görüntüsü nasıl alınır"
    assert ConversationStore._auto_title("```py\nx=1\n```") == "Yeni sohbet"
    assert ConversationStore._auto_title("") == "Yeni sohbet"


def test_auto_title_truncates_long_sentence():
    title = ConversationStore._auto_title("kelime " * 40)
    assert len(title) == 73 and title.endswith("…")


def test_list_derives_title_for_legacy_record(tmp_path):
    store = ConversationStore(tmp_path / "convs.json")
    c = store.create()
    store.append(c["id"], "user", "Bugün hava nasıl? Yağmur yağacak mı?")
    # eski kayıt taklidi: başlık hiç türetilmemiş
    c["title"] = "Yeni sohbet"
    store._save()
    listed = ConversationStore(tmp_path / "convs.json").list()
    assert listed[0]["title"] == "Bugün hava nasıl"   # son noktalama normalize edilir


# --------------------------------------------------------------------------
# M10 — favicon / bağlantı önizleme proxy'si
# --------------------------------------------------------------------------

def test_favicon_fetches_and_caches(preview_client):
    client, calls, cache, _ = preview_client
    url = "https://example.com/yazi"
    r = client.get("/api/favicon", params={"url": url})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/png")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in r.headers["content-security-policy"]
    assert r.content == PNG
    assert len(calls) == 1                       # google s2 ilk denemede bulundu
    assert calls[0].startswith("https://www.google.com/s2/favicons")
    assert list(cache.glob("*.img.png"))

    assert client.get("/api/favicon", params={"url": url}).content == PNG
    assert len(calls) == 1                       # ikinci istek diskten


def test_favicon_raw_mode_uses_exact_url(preview_client):
    client, calls, _, _ = preview_client
    url = "https://cdn.example.com/logo.png"
    assert client.get("/api/favicon",
                      params={"url": url, "raw": 1}).status_code == 200
    assert calls == [url]


def test_favicon_rejects_non_http_and_blocked_url(preview_client):
    client, _, _, monkeypatch = preview_client
    assert client.get("/api/favicon",
                      params={"url": "file:///etc/passwd"}).status_code == 400
    monkeypatch.setattr(research, "_gate_url",
                        lambda url: (_ for _ in ()).throw(
                            HTTPException(403, "yasak")))
    assert client.get("/api/favicon",
                      params={"url": "https://example.com"}).status_code == 403


def test_favicon_miss_is_cached_briefly(preview_client, monkeypatch):
    client, calls, cache, _ = preview_client

    def boom(url: str, timeout: int = 8):
        calls.append(url)
        raise OSError("network down")

    monkeypatch.setattr(research, "_download", boom)
    assert client.get("/api/favicon",
                      params={"url": "https://none.example"}).status_code == 404
    assert client.get("/api/favicon",
                      params={"url": "https://none.example"}).status_code == 404
    assert len(calls) == 2                       # s2 + site favicon, sonra miss TTL
    stamp = next(cache.glob("*.stamp"))
    assert stamp.read_text() == "0"


def test_linkpreview_extracts_and_caches(preview_client):
    client, calls, cache, monkeypatch = preview_client
    html = (b"<html><head><title>  Ornek  \n Sayfa </title>"
            b'<meta property="og:image" content="/img/pay.png">'
            b"</head></html>")
    monkeypatch.setattr(
        research, "_download",
        lambda url, timeout=8: (calls.append(url), (html, "text/html"))[1])
    r = client.get("/api/linkpreview",
                   params={"url": "https://example.com/yazi"})
    assert r.status_code == 200
    assert r.json() == {
        "url": "https://example.com/yazi",
        "title": "Ornek Sayfa",
        "og_image": "https://example.com/img/pay.png",
    }
    assert client.get("/api/linkpreview",
                      params={"url": "https://example.com/yazi"}).json() == r.json()
    assert len(calls) == 1
    assert len(list(cache.glob("*.json"))) == 1


def test_linkpreview_rejects_non_http(preview_client):
    client, _, _, _ = preview_client
    assert client.get("/api/linkpreview",
                      params={"url": "javascript:1"}).status_code == 400
