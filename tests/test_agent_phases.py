"""Ajan katmanı Faz 2-4 — ayar şeması + routing geri beslemesi."""
from marjio.core.settings import SCHEMA, SettingsStore
from marjio.server import app as _srv  # noqa: F401 — store bağlama için


def _store(tmp_path=None):
    import tempfile
    from pathlib import Path
    d = tmp_path or Path(tempfile.mkdtemp())
    return SettingsStore(d / "settings.json")


class TestPhaseSettings:
    def test_specs_registered(self):
        assert "plan_first" in SCHEMA["chat"]
        assert "reflection" in SCHEMA["chat"]
        assert "native_tools" in SCHEMA["models"]

    def test_defaults(self, tmp_path):
        st = _store(tmp_path)
        assert st.get("chat", "plan_first") is True
        assert st.get("chat", "reflection") is False
        assert st.get("models", "native_tools") is True


class TestTaskHealthFeedback:
    def test_set_health_signature(self):
        # Faz 4'ün çağırdığı API — (model, ok, ms_süre)
        from marjio.core.routing import routing
        routing.set_health("__test_model__", True, 123)
