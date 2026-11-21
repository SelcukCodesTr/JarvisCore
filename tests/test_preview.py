"""Canlı önizleme endpoint testleri."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fastapi.testclient import TestClient
from jarviscore.server.app import app

client = TestClient(app)


def test_preview_rejects_non_html(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    r = client.get("/api/preview", params={"path": str(f)})
    assert r.status_code == 400


def test_preview_404_missing(tmp_path):
    f = tmp_path / "yok.html"
    r = client.get("/api/preview", params={"path": str(f)})
    assert r.status_code in (403, 404)


def test_preview_serves_html(tmp_path):
    f = tmp_path / "sayfa.html"
    f.write_text("<h1>Merhaba</h1>", encoding="utf-8")
    r = client.get("/api/preview", params={"path": str(f)})
    assert r.status_code == 200
    assert "Merhaba" in r.text
