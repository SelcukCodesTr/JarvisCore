"""Stack-bazlı ajan ipuçları — detect_stack/stack_hint + swarm enjeksiyonu."""

import pytest

import marjio.server.app as srv
from marjio.core import subagents


@pytest.fixture(autouse=True)
def _no_swarm_plan_approval(monkeypatch):
    """Kullanıcının swarm.plan_approval tercihi testi etkilemesin.
    _run_swarm modül global'indeki settings nesnesini yamalar."""
    from marjio.server.routes.chat import _impl_team
    real_get = _impl_team.settings.get

    def _get(group, key, default=None, *a, **kw):
        if group == "swarm" and key == "plan_approval":
            return False
        return real_get(group, key, default, *a, **kw)

    monkeypatch.setattr(_impl_team.settings, "get", _get)


class TestDetectStack:
    def test_python_by_extension(self):
        assert subagents.detect_stack(
            "core/dod.py dosyasını incele") == "python"

    def test_js_by_extension(self):
        assert subagents.detect_stack("web/js/10-chat.js") == "javascript"

    def test_sql_by_keyword(self):
        assert subagents.detect_stack("sqlite sorgusunu optimize et") == "sql"

    def test_web_by_extension(self):
        assert subagents.detect_stack("index.html stillerini düzelt") == "web"

    def test_no_match(self):
        assert subagents.detect_stack("kahve tarifi yaz") is None
        assert subagents.detect_stack("") is None
        assert subagents.detect_stack(None) is None

    def test_first_rule_wins(self):
        # .py hem python kuralında; js ve sql karışık metinde ilk kural
        assert subagents.detect_stack("a.py ve b.js") == "python"


class TestStackHint:
    def test_hint_contains_checklist(self):
        h = subagents.stack_hint("test_dod.py'yi review et")
        assert "PYTHON" in h
        assert "kontrol listesi" in h.lower()

    def test_no_stack_empty(self):
        assert subagents.stack_hint("bir şeyler yap") == ""


class TestSwarmStackInjection:
    """Alt görev metninde yığın tespit edilirse role_prompt'a hint eklenir."""

    def test_hint_reaches_subtask_prompt(self, monkeypatch):
        seen = []

        def fake(body, on_delta=None):
            msg = body.message
            if msg.startswith("[GÖREV BÖLME"):
                return {"reply": "1) dod.py'yi incele ve hata bul\n"
                                 "2) README'yi güncelle uzun metin"}
            if msg.startswith("[ALT GÖREV 1"):
                seen.append(msg)
                return {"reply": "bulgu yok"}
            if msg.startswith("[ALT GÖREV 2"):
                return {"reply": "tamam"}
            if msg.startswith("[SENTEZ"):
                return {"reply": "S"}
            return {"reply": "x"}

        monkeypatch.setattr(srv, "_chat_impl", fake)
        srv._run_swarm("inceleme yap", project_id=None)
        assert seen and "PYTHON" in seen[0]
        assert "kontrol listesi" in seen[0].lower()
