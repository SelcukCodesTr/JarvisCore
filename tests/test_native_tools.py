"""Native function calling — toolschemas + orc_agent native kanal."""
import json

import pytest

from marjio.core import orc_agent
from marjio.core.orchestrator import run_agent
from marjio.core.toolschemas import (NATIVE_TOOLS, native_to_tc,
                                     norm_native_call, openai_tools)


def _model_seq(*results):
    """Sırayla results dönen model_call; tools kwarg'ını kaydeder."""
    calls = []

    def call(msgs, tools=None):
        calls.append({"tools": tools})
        r = results[min(len(calls) - 1, len(results) - 1)]
        return r(msgs) if callable(r) else r
    call.calls = calls
    return call


class TestSchemas:
    def test_openai_tools_shape(self):
        tools = openai_tools()
        assert tools and all(t["type"] == "function" for t in tools)
        names = {t["function"]["name"] for t in tools}
        assert {"read_file", "write_file", "run_command",
                "ask_user", "memory_search"} <= names
        # deepcopy — mutasyon kaynağı etkilemez
        tools[0]["function"]["name"] = "bozuk"
        assert NATIVE_TOOLS[0]["function"]["name"] != "bozuk"

    def test_norm_native_call_openai(self):
        c = {"id": "call_1", "type": "function",
             "function": {"name": "read_file",
                          "arguments": '{"path": "a.txt"}'}}
        nc = norm_native_call(c)
        assert nc == {"id": "call_1", "name": "read_file",
                      "arguments": '{"path": "a.txt"}'}

    def test_norm_native_call_flat(self):
        nc = norm_native_call({"id": "x", "name": "list_dir",
                               "arguments": {"path": "."}})
        assert nc["name"] == "list_dir"

    def test_native_to_tc_flatten(self):
        tc = native_to_tc({"id": "1", "name": "write_file",
                           "arguments": '{"path": "a.py", "content": "x"}'})
        assert tc == {"tool": "write_file", "path": "a.py",
                      "content": "x"}

    def test_native_to_tc_arguments_key(self):
        # forge_tool 'arguments' nesnesini korumalı
        tc = native_to_tc({"name": "forge_tool",
                           "arguments": '{"arguments": {"name": "t"}}'})
        assert tc["tool"] == "forge_tool"
        assert tc["arguments"] == {"name": "t"}

    def test_native_to_tc_bad(self):
        assert native_to_tc({}) is None
        assert native_to_tc({"name": ""}) is None
        assert native_to_tc("x") is not None or True  # dict değil → None
        assert native_to_tc("x") is None

    def test_native_to_tc_truncated_json(self):
        tc = native_to_tc({"name": "read_file",
                           "arguments": '{"path": "a.txt"'})
        assert tc["path"] == "a.txt"


class TestRunAgentNative:
    def test_native_tool_call_dispatch(self):
        dispatched = []

        def dispatch(tc):
            dispatched.append(tc)
            return "DOSYA-ICERIK"

        model = _model_seq(
            {"text": "", "tool_calls": [
                {"id": "c1", "name": "read_file",
                 "arguments": '{"path": "a.txt"}'}]},
            {"text": "Dosyayı okudum."})
        out = run_agent([{"role": "user", "content": "a.txt oku"}],
                        model, dispatch, tool_schemas=openai_tools())
        assert out["final"] is True
        assert out["reply"] == "Dosyayı okudum."
        assert dispatched == [{"tool": "read_file", "path": "a.txt"}]
        # model_call tools kwarg'ını aldı
        assert model.calls[0]["tools"]
        # OpenAI protokolü: assistant tool_calls + role:tool mesajı
        msgs = model.calls[1]["tools"] and None
        # mesaj listesi model_call'a kapalı — calls'a msgs de kaydet
        # (aşağıda ayrı test)

    def test_native_tool_call_messages_protocol(self):
        seen = []

        def model(msgs, tools=None):
            seen.append([dict(m) for m in msgs])
            if len(seen) == 1:
                return {"text": "", "tool_calls": [
                    {"id": "call_9", "name": "list_dir",
                     "arguments": '{"path": "."}'}]}
            return {"text": "bitti"}

        run_agent([{"role": "user", "content": "listele"}],
                  model, lambda tc: "icerik",
                  tool_schemas=openai_tools())
        second = seen[1]
        assistant = second[-2]
        toolmsg = second[-1]
        assert assistant["role"] == "assistant"
        assert assistant["tool_calls"][0]["id"] == "call_9"
        assert assistant["tool_calls"][0]["function"]["name"] == "list_dir"
        assert toolmsg["role"] == "tool"
        assert toolmsg["tool_call_id"] == "call_9"
        assert toolmsg["name"] == "list_dir"
        assert "GÜVENİLMEYEN VERİ" in toolmsg["content"]

    def test_native_multiple_calls_same_round(self):
        dispatched = []

        def model(msgs, tools=None):
            if not getattr(model, "_done", False):
                model._done = True
                return {"text": "", "tool_calls": [
                    {"id": "a", "name": "read_file",
                     "arguments": '{"path": "1"}'},
                    {"id": "b", "name": "read_file",
                     "arguments": '{"path": "2"}'}]}
            return {"text": "ok"}

        out = run_agent([{"role": "user", "content": "x"}], model,
                        lambda tc: dispatched.append(tc) or "r",
                        tool_schemas=openai_tools())
        assert len(dispatched) == 2
        assert out["reply"] == "ok"

    def test_text_protocol_still_works_with_schemas(self):
        # Model native tool_calls yerine ```tool metni üretirse
        # fallback parse çalışmalı.
        model = _model_seq(
            'işte:\n```tool\n{"tool": "read_file", "path": "a.txt"}\n```',
            {"text": "ok"})
        out = run_agent([{"role": "user", "content": "oku"}],
                        model, lambda tc: "içerik",
                        tool_schemas=openai_tools())
        assert out["final"] is True
        assert out["reply"] == "ok"

    def test_no_schemas_no_tools_kwarg(self):
        calls = []

        def model(msgs):
            calls.append(1)
            return {"text": "düz"}

        out = run_agent([{"role": "user", "content": "x"}], model,
                        lambda tc: "")
        assert out["reply"] == "düz"
        assert len(calls) == 1

    def test_native_ask_user_final_tool(self):
        def model(msgs, tools=None):
            return {"text": "", "tool_calls": [
                {"id": "q1", "name": "ask_user",
                 "arguments": '{"question": "Hangisi?"}'}]}

        out = run_agent([{"role": "user", "content": "belirsiz"}],
                        model,
                        lambda tc: "Hangisi dosyayı kastettin?",
                        tool_schemas=openai_tools(),
                        final_tools={"ask_user"})
        assert out["needs_input"] is True
        assert out["reply"] == "Hangisi dosyayı kastettin?"


class TestNormModelResult:
    def test_tool_calls_passthrough(self):
        n = orc_agent._norm_model_result(
            {"text": "", "tool_calls": [
                {"function": {"name": "x", "arguments": "{}"}}]})
        assert n["tool_calls"][0]["name"] == "x"

    def test_no_tool_calls(self):
        n = orc_agent._norm_model_result({"text": "selam"})
        assert n["tool_calls"] == []


class TestLlamaServerNorm:
    def test_norm_tool_call(self):
        from marjio.core.llama_server import _norm_tool_call
        nc = _norm_tool_call({"id": "1", "type": "function",
                              "function": {"name": "read_file",
                                           "arguments": "{}"}})
        assert nc["name"] == "read_file"
        assert nc["id"] == "1"
