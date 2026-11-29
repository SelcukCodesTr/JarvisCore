"""Ben & Marjio paneli paketi — regresyon testleri.

Kapsam:
- persona.update: öğrenilen kayıt metin düzeltme
- userprofile.status: top_keywords/style_votes/style_avg alanları
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from marjio.core import persona, userprofile


@pytest.fixture()
def store(tmp_path):
    return persona.PersonaStore(tmp_path / "persona.json")


class TestPersonaUpdate:
    def test_update_text(self, store):
        e = store.learn("user", "tercih", "uzun cevap istiyorum")
        out = store.update(e["id"], "kısa ve net cevap  istiyorum")
        assert out["text"] == "kısa ve net cevap istiyorum"
        assert store.entries("user")[0]["text"] == "kısa ve net cevap istiyorum"

    def test_update_missing_and_empty(self, store):
        e = store.learn("user", "fact", "bir olgu")
        assert store.update("yok-boyle", "x") is None
        assert store.update(e["id"], "   ") is None
        # metin değişmedi
        assert store.entries("user")[0]["text"] == "bir olgu"

    def test_first_activity_falls_back_to_born(self, store):
        st = store.marjio_stats()
        assert st["born_ts"]
        assert st["first_activity_ts"]  # born_ts'e düşer


class TestUserprofileStatus:
    def test_new_fields(self, monkeypatch, tmp_path):
        monkeypatch.setattr(userprofile, "_path",
                            lambda: tmp_path / "up.json")
        userprofile.reset()
        userprofile.observe("kısa cevap ver lütfen")
        userprofile.observe("python kodu yaz")
        st = userprofile.status()
        assert st["messages"] == 2
        assert "top_keywords" in st and isinstance(st["top_keywords"], list)
        assert "style_votes" in st and "style_avg" in st
        # iç sayaçlar dışarı sızmaz
        assert not any(k.startswith("_") for k in st["style_votes"])
        assert set(st["style_avg"]) == {"len", "emoji", "questions"}
