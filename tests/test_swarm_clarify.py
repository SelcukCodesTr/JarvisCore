"""Faz F — netleştirme (ask_user) ve swarm alt-ajan orkestrasyonu.

ask_user: model ```tool {"tool":"ask_user"}``` üretirse run_agent
turu erken kapatır, soru kullanıcıya döner; cevap sonraki turda
gelir. /bol (_run_swarm): planlayıcı görevi böler, her alt görev
izole bağlamla ayrı ajan turu çalıştırır, sentezci birleştirir.
"""

import pytest

import marjio.server.app as srv
from marjio.core.orchestrator import run_agent


@pytest.fixture(autouse=True)
def _no_swarm_plan_approval(monkeypatch):
    """Kullanıcının data/settings.json'daki swarm.plan_approval
    tercihi testleri etkilemesin — plan-onay kolu ayrı test edilmeli.
    _run_swarm modül global'indeki settings nesnesini yamalar
    (srv.settings testlerde değiştirilebiliyor)."""
    from marjio.server.routes.chat import _impl_team
    real_get = _impl_team.settings.get

    def _get(group, key, default=None, *a, **kw):
        if group == "swarm" and key == "plan_approval":
            return False
        return real_get(group, key, default, *a, **kw)

    monkeypatch.setattr(_impl_team.settings, "get", _get)


class TestAskUser:
    def test_final_tool_stops_agent(self):
        """ask_user çağrısı ajan döngüsünü erken kapatır."""
        calls = {"n": 0}

        def model(m):
            calls["n"] += 1
            return {"text": '```tool\n{"tool":"ask_user",'
                            '"question":"Hangi klasöre yazayım?"}\n```',
                    "finish_reason": "stop"}

        out = run_agent([{"role": "user", "content": "x"}], model,
                        lambda t: "Hangi klasöre yazayım?",
                        final_tools={"ask_user"})
        assert out["needs_input"] is True
        assert out["final"] is True
        assert out["reply"] == "Hangi klasöre yazayım?"
        assert calls["n"] == 1  # ikinci model turu istenmedi

    def test_final_tools_none_keeps_loop(self):
        """final_tools verilmezse ask_user normal araç gibi akar."""
        seq = iter([
            {"text": '```tool\n{"tool":"ask_user",'
                     '"question":"Soru?"}\n```'},
            {"text": "Cevap geldi, devam."},
        ])
        out = run_agent([{"role": "user", "content": "x"}],
                        lambda m: next(seq),
                        lambda t: "Soru?")
        assert out.get("needs_input") is not True
        assert out["reply"] == "Cevap geldi, devam."

    def test_ask_user_dispatch(self):
        res = srv._dispatch_intent(
            {"tool": "ask_user", "question": "Nereye kaydedeyim?"})
        assert res["reply"] == "Nereye kaydedeyim?"
        assert res.get("needs_input") is True

    def test_ask_user_empty_question_fallback(self):
        res = srv._dispatch_intent({"tool": "ask_user"})
        assert res["reply"]


class TestParseSubtasks:
    def test_numbered_list(self):
        text = "1) README.md yaz\n2) test dosyası ekle\n3) CI yaml oluştur"
        subs = srv._parse_subtasks(text)
        assert subs == ["README.md yaz", "test dosyası ekle",
                        "CI yaml oluştur"]

    def test_bullet_fallback(self):
        text = "- ilk görev burada\n- ikinci görev burada"
        assert len(srv._parse_subtasks(text)) == 2

    def test_limit(self):
        text = "\n".join(f"{i}) görev numarası {i} için" for i in range(1, 8))
        assert len(srv._parse_subtasks(text)) == 3

    def test_garbage(self):
        assert srv._parse_subtasks("kısa") == []
        assert srv._parse_subtasks("") == []


class TestRunSwarm:
    def _fake_chat(self, plan="1) A görevi uzun metin\n2) B görevi uzun metin",
                   sub1="A sonucu", sub2="B sonucu",
                   synth="final sentez"):
        def fake(body, on_delta=None):
            msg = body.message
            if msg.startswith("[GÖREV BÖLME"):
                return {"reply": plan}
            if msg.startswith("[ALT GÖREV 1"):
                return {"reply": sub1, "tools": ["write_file"]}
            if msg.startswith("[ALT GÖREV 2"):
                return {"reply": sub2, "tools": []}
            if msg.startswith("[SENTEZ"):
                return {"reply": synth}
            return {"reply": "tek"}
        return fake

    def test_swarm_full_flow(self, monkeypatch):
        monkeypatch.setattr(srv, "_chat_impl", self._fake_chat())
        out = srv._run_swarm("bir şey yap", project_id=None)
        assert out["ok"] is True
        assert len(out["passes"]) == 2
        assert "final sentez" in out["reply"]
        assert out["used"].startswith("swarm:")
        assert "```uicard" in out["reply"]

    def test_swarm_single_fallback(self, monkeypatch):
        monkeypatch.setattr(
            srv, "_chat_impl",
            self._fake_chat(plan="plan yok, tek parça"))
        out = srv._run_swarm("basit iş", project_id=None)
        assert out["ok"] is True
        assert "bölünemedi" in out.get("note", "")
        assert len(out["passes"]) == 1

    def test_swarm_ctx_accumulates(self, monkeypatch):
        """İkinci alt görev, birincinin çıktısını bağlam olarak alır."""
        seen = []

        def fake(body, on_delta=None):
            msg = body.message
            if msg.startswith("[ALT GÖREV 2"):
                seen.append(msg)
                return {"reply": "B"}
            if msg.startswith("[GÖREV BÖLME"):
                return {"reply": "1) A görevi uzun metin\n"
                                 "2) B görevi uzun metin"}
            if msg.startswith("[ALT GÖREV 1"):
                return {"reply": "A-özel-çıktı"}
            if msg.startswith("[SENTEZ"):
                return {"reply": "S"}
            return {"reply": "x"}

        monkeypatch.setattr(srv, "_chat_impl", fake)
        srv._run_swarm("görev", project_id=None)
        assert seen and "A-özel-çıktı" in seen[0]
