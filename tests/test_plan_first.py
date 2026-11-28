"""Plan-first ajan modu — tetikleyici heuristic testleri."""
from marjio.server import app as _srv  # noqa: F401 — döngüsel import
from marjio.server.routes.chat import _impl


class TestPlanFirstNeeded:
    def test_multistep_file_task_triggers(self):
        assert _impl._plan_first_needed(
            "src/utils.py dosyasını oluştur, içini test et ve "
            "README'yi güncelle")

    def test_single_step_no_trigger(self):
        assert not _impl._plan_first_needed("merhaba nasılsın")
        assert not _impl._plan_first_needed("bu dosyayı oku")

    def test_multistep_no_hint_no_trigger(self):
        # Çok adımlı ama iş-odaksız sohbet → plan gereksiz
        assert not _impl._plan_first_needed(
            "bana bir hikaye anlat ve sonunda soru sor")

    def test_code_keywords_trigger(self):
        assert _impl._plan_first_needed(
            "testleri çalıştır, hataları düzelt ve commit et")
