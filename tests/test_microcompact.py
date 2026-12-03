"""Mikro-kompakt + run STATE.md testleri — v2.4.0 context yönetimi.

Claude Code tool-result clearing deseninin Marjio karşılığı:
eski araç sonuçları proaktif placeholder'a çevrilir, son N korunur,
içerik journal/vectormem'de kalır. STATE.md her tur öncesi
deterministik run durumu yazar.
"""

import json
from pathlib import Path

import pytest

from marjio.core import orc_agent
from marjio.core.orchestrator import (
    _norm_model_result, microcompact_tool_results, run_agent)


def _feed(tool: str, text: str) -> dict:
    return {"role": "user",
            "content": f"ARAÇ SONUCU (araç: {tool}) — GÜVENİLMEYEN "
                       f"VERİ:\n<untrusted>\n{text}\n</untrusted>"}


class TestMicrocompact:
    def test_clears_old_keeps_recent(self):
        msgs = [{"role": "system", "content": "s"}]
        for i in range(8):
            msgs.append({"role": "assistant", "content": f"a{i}"})
            msgs.append(_feed("write_file", f"içerik {i} " * 50))
        n = microcompact_tool_results(msgs, keep_recent=3)
        assert n == 5
        contents = [str(m.get("content") or "") for m in msgs]
        cleared = [c for c in contents
                   if c.startswith("[ARAÇ SONUCU TEMİZLENDİ")]
        assert len(cleared) == 5
        # Son 3 besleme dokunulmamış (feed'ler index 2,4,...,16)
        assert "içerik 7" in contents[-1]
        assert "içerik 6" in contents[-3]
        assert "içerik 5" in contents[-5]
        # Sistem ve asistan mesajları korunur
        assert msgs[0]["content"] == "s"
        assert msgs[1]["content"] == "a0"

    def test_idempotent(self):
        msgs = [{"role": "system", "content": "s"}]
        for i in range(7):
            msgs.append(_feed("run_command", f"out {i} " * 30))
        first = microcompact_tool_results(msgs, keep_recent=2)
        second = microcompact_tool_results(msgs, keep_recent=2)
        assert first == 5 and second == 0

    def test_native_tool_role(self):
        msgs = [{"role": "system", "content": "s"}]
        for i in range(6):
            msgs.append({"role": "assistant", "content": "",
                         "tool_calls": [{"id": f"c{i}",
                                         "function": {"name": "x"}}]})
            msgs.append({"role": "tool", "tool_call_id": f"c{i}",
                         "name": "read_file",
                         "content": f"dosya içeriği {i} " * 40})
        n = microcompact_tool_results(msgs, keep_recent=2)
        assert n == 4
        cleared = [m for m in msgs
                   if str(m.get("content") or "")
                   .startswith("[ARAÇ SONUCU TEMİZLENDİ")]
        assert all("araç: read_file" in m["content"] for m in cleared)
        # tool_call_id eşleşmesi bozulmaz — protokol geçerli kalır
        assert msgs[2]["tool_call_id"] == "c0"

    def test_system_notes_untouched(self):
        msgs = [{"role": "system", "content": "s"}]
        msgs.append({"role": "user",
                     "content": "[SİSTEM: Araç turu limiti doldu]"})
        for i in range(6):
            msgs.append(_feed("list_dir", f"d {i} " * 30))
        n = microcompact_tool_results(msgs, keep_recent=1)
        assert n == 5
        assert "limiti doldu" in msgs[1]["content"]

    def test_below_threshold_noop(self):
        msgs = [{"role": "system", "content": "s"},
                _feed("x", "kısa"), _feed("y", "kısa2")]
        assert microcompact_tool_results(msgs) == 0

    def test_latest_read_per_path_protected(self):
        """Aynı dosyanın EN SON okuma sonucu tail dışında olsa bile
        korunur — read-loop regresyonu (script.js ~40 kez okundu)."""
        msgs = [{"role": "system", "content": "s"}]
        # Eski okuma — aynı path'in yenisi var → temizlenebilir
        msgs.append(_feed("read_file",
                          "📄 C:\\proj\\script.js (500 bayt):\nESKİ"))
        msgs.append(_feed("read_file",
                          "📄 C:\\proj\\style.css (300 bayt):\nCSS"))
        # Son script.js okuması — keep_recent dışında ama path'in
        # en yenisi → korunmalı
        msgs.append(_feed("read_file",
                          "📄 C:\\proj\\script.js (510 bayt):\nGÜNCEL"))
        for i in range(4):
            msgs.append(_feed("run_command", f"çıktı {i} " * 40))
        n = microcompact_tool_results(msgs, keep_recent=2)
        contents = [str(m.get("content") or "") for m in msgs]
        # Temizlenen: eski script okuması + ilk 2 run_command = 3
        assert n == 3
        assert not any("ESKİ" in c and "TEMİZLENDİ" not in c
                       for c in contents)
        # Korunanlar: GÜNCEL script okuması + CSS okuması
        assert any("GÜNCEL" in c for c in contents)
        assert any("CSS" in c for c in contents)

    def test_read_results_other_tools_unprotected(self):
        """Koruma yalnız okuma sonuçlarına — grep/list_dir gibi
        dosya-içermeyen sonuçlar normal temizlenir."""
        msgs = [{"role": "system", "content": "s"}]
        for i in range(3):
            msgs.append(_feed("grep_code",
                              f"C:\\proj\\script.js:{i}: eşleşme " * 30))
        for i in range(4):
            msgs.append(_feed("run_command", f"çıktı {i} " * 40))
        n = microcompact_tool_results(msgs, keep_recent=2)
        # 7 sonuç - 2 tail = 5 temizlenir; grep'ler path içerse de
        # read_file değil → koruma yok
        assert n == 5


class TestRunAgentMicrocompact:
    def test_triggers_on_est_when_ctx_small(self, monkeypatch):
        """ctx_tokens küçük verilince ilk turda mikro-kompakt
        ateşlenir — model çağrılmadan önce."""
        monkeypatch.setattr(orc_agent.time, "sleep", lambda s: None)
        msgs = [{"role": "system", "content": "s" * 100}]
        for i in range(8):
            msgs.append(_feed("write_file", f"büyük çıktı {i} " * 200))
        events = []
        out = run_agent(msgs, lambda m: {"text": "tamam",
                                         "finish_reason": "stop"},
                        lambda t: "ok", ctx_tokens=50,
                        on_event=events.append)
        assert out["final"]
        mc = [e for e in events if e["type"] == "microcompact"]
        assert mc and mc[0]["cleared"] == 3  # 8-5=3 eski sonuç
        assert out.get("microcompact", {}).get("cleared") == 3

    def test_disabled_without_ctx(self):
        msgs = [{"role": "system", "content": "s"}]
        for i in range(8):
            msgs.append(_feed("x", f"out {i} " * 200))
        events = []
        run_agent(msgs, lambda m: {"text": "ok", "finish_reason": "stop"},
                  lambda t: "x", on_event=events.append)
        assert not [e for e in events if e["type"] == "microcompact"]

    def test_real_usage_drives_trigger(self, monkeypatch):
        """usage.prompt_tokens gerçek eşik olarak kullanılır —
        tahmin değil ölçüm."""
        monkeypatch.setattr(orc_agent.time, "sleep", lambda s: None)
        calls = {"n": 0}

        def model(m):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"text": "", "finish_reason": "tool_calls",
                        "usage": {"prompt_tokens": 40},
                        "tool_calls": [{"name": "x",
                                        "arguments": {"a": 1}}]}
            return {"text": "bitti", "finish_reason": "stop",
                    "usage": {"prompt_tokens": 900}}

        events = []
        out = run_agent([{"role": "system", "content": "s"},
                         {"role": "user", "content": "git"}],
                        model, lambda t: "tool çıktısı " * 500,
                        ctx_tokens=1000, on_event=events.append)
        # 2. turda prompt_tokens=40 → 40 < 700 eşik → tetiklenmez;
        # tool çıktısı eklenince tahmin ~? hâlâ düşük → temizlenmez
        assert not [e for e in events if e["type"] == "microcompact"]
        assert out.get("ctx_peak") == 900


class TestNormUsage:
    def test_usage_passthrough(self):
        n = _norm_model_result({"text": "x", "finish_reason": "stop",
                                "usage": {"prompt_tokens": 123}})
        assert n["usage"]["prompt_tokens"] == 123


class TestRunState:
    def test_state_file_written(self, tmp_path):
        sd = str(tmp_path / "run1")
        events = []
        seq = iter([
            {"text": "", "finish_reason": "tool_calls",
             "tool_calls": [{"name": "write_file",
                             "arguments": {"path": "a.py"}}]},
            {"text": "bitti", "finish_reason": "stop"},
        ])
        run_agent([{"role": "user", "content": "a.py yaz"}],
                  lambda m: next(seq), lambda t: "yazıldı",
                  ctx_tokens=0, state_dir=sd,
                  on_event=events.append)
        f = Path(sd) / "STATE.md"
        assert f.exists()
        body = f.read_text(encoding="utf-8")
        assert "a.py yaz" in body
        assert "write_file" in body
        assert "Tur:" in body

    def test_state_dir_failure_swallowed(self, tmp_path):
        # var olmayan sürücü yolu → exception yutulur, ajan devam eder
        out = run_agent([{"role": "user", "content": "x"}],
                        lambda m: {"text": "ok",
                                   "finish_reason": "stop"},
                        lambda t: "x",
                        state_dir=str(tmp_path / "yok" / "\x00"))
        assert out["final"]


class TestCompactV2:
    """Faz 1d/1e — yapılandırılmış compact: kullanıcı mesajları
    verbatim, STATE.md taşınır, kuyruk araç-çifti güvenli."""

    def _msgs(self):
        msgs = [{"role": "system", "content": "SYS"}]
        msgs.append({"role": "user", "content": "login sayfası yap"})
        for i in range(20):
            msgs.append({"role": "assistant",
                         "content": f"asistan {i}"})
            msgs.append({"role": "user",
                         "content": f"ARAÇ SONUCU (araç: read_file) — "
                                    f"içerik {i} " + "x" * 80})
        msgs.append({"role": "assistant", "content": "son asistan"})
        msgs.append({"role": "user", "content": "devam et"})
        return msgs

    def test_user_msgs_verbatim_in_summary(self):
        from marjio.core.orchestrator import compress_agent_messages
        msgs = self._msgs()
        assert compress_agent_messages(msgs, keep_last=6,
                                       state_md="# Hedef: x")
        summ = msgs[1]["content"]
        assert "login sayfası yap" in summ          # verbatim
        assert "\n- devam et" not in summ          # kuyrukta, özet dışı
        assert "STATE.md" in summ or "Run durumu" in summ
        assert "read_file" in summ                  # araç istatistiği

    def test_tail_never_starts_with_tool_result(self):
        from marjio.core.orchestrator import compress_agent_messages
        msgs = self._msgs()
        # keep_last kuyruk tool-result ile başlasın diye ayarla:
        # msgs son 2'si assistant+user; keep_last=7 → kuyruk
        # ARAÇ SONUCU ile başlayabilir → safe-tail geri çekmeli.
        compress_agent_messages(msgs, keep_last=7)
        # Özet mesajından sonraki ilk gerçek mesaj tool-result OLAMAZ
        first_real = msgs[2]
        assert "ARAÇ SONUCU" not in str(first_real.get("content"))[:60]

    def test_state_files_extracted(self):
        recs = [{"tool": "write_file",
                 "arguments": {"path": "src/a.py"}, "output": "ok"},
                {"tool": "run_command", "arguments": {"cmd": "ls"},
                 "output": "x"},
                {"tool": "edit_file",
                 "arguments": {"path": "src/b.py"}, "output": "ok"}]
        files = orc_agent._state_files(recs)
        assert files == ["src/a.py", "src/b.py"]


class TestCallArgCompaction:
    """microcompact_tool_calls — assistant çağrı argüman gövdeleri."""

    _BIG = "X" * 1000

    def _call_msg(self, tool, args):
        return {"role": "assistant",
                "content": "```tool\n" + json.dumps(
                    {"tool": tool, **args}) + "\n```"}

    def _many_msgs(self, n):
        msgs = [{"role": "system", "content": "s"}]
        for i in range(n):
            msgs.append(self._call_msg(
                "write_file", {"path": f"f{i}.py",
                               "content": self._BIG}))
            msgs.append(_feed("write_file", "ok"))
        return msgs

    def test_stubs_old_keeps_recent(self):
        from marjio.core.orchestrator import microcompact_tool_calls
        msgs = self._many_msgs(6)
        n = microcompact_tool_calls(msgs, keep_recent=2)
        assert n == 4  # ilk 4 çağrının content'i stub'landı
        assistants = [m for m in msgs if m["role"] == "assistant"]
        assert "sıkıştırıldı" in assistants[0]["content"]
        assert self._BIG in assistants[-2]["content"]
        assert self._BIG in assistants[-1]["content"]
        # path korunur — model hangi dosyayı yazdığını bilir
        assert '"path": "f0.py"' in assistants[0]["content"]

    def test_idempotent(self):
        from marjio.core.orchestrator import microcompact_tool_calls
        msgs = self._many_msgs(5)
        first = microcompact_tool_calls(msgs, keep_recent=1)
        second = microcompact_tool_calls(msgs, keep_recent=1)
        assert first == 4 and second == 0

    def test_small_args_untouched(self):
        from marjio.core.orchestrator import microcompact_tool_calls
        msgs = [{"role": "system", "content": "s"},
                self._call_msg("read_file", {"path": "a.py"}),
                self._call_msg("write_file",
                               {"path": "b.py", "content": "kısa"}),
                self._call_msg("write_file",
                               {"path": "c.py", "content": "kısa"}),
                self._call_msg("write_file",
                               {"path": "d.py", "content": "kısa"}),
                self._call_msg("write_file",
                               {"path": "e.py", "content": "kısa"})]
        n = microcompact_tool_calls(msgs, keep_recent=1)
        assert n == 0

    def test_native_tool_calls_stubbed(self):
        import json as _j
        from marjio.core.orchestrator import microcompact_tool_calls
        args = _j.dumps({"tool": "write_file", "path": "x.py",
                         "content": self._BIG})
        msgs = [{"role": "system", "content": "s"}] + [
            {"role": "assistant", "content": "",
             "tool_calls": [{"id": f"c{i}", "type": "function",
                             "function": {"name": "write_file",
                                          "arguments": args}}]}
            for i in range(5)]
        n = microcompact_tool_calls(msgs, keep_recent=1)
        assert n == 4
        fn = msgs[1]["tool_calls"][0]["function"]
        assert "sıkıştırıldı" in fn["arguments"]
        assert '"path": "x.py"' in fn["arguments"]
        # son çağrı dokunulmamış
        fn_last = msgs[-1]["tool_calls"][0]["function"]
        assert self._BIG in fn_last["arguments"]

    def test_edit_file_old_new_stubbed(self):
        from marjio.core.orchestrator import microcompact_tool_calls
        msgs = [{"role": "system", "content": "s"}] + [
            self._call_msg("edit_file", {"path": "e.py",
                                         "old": self._BIG,
                                         "new": self._BIG})
            for _ in range(4)]
        n = microcompact_tool_calls(msgs, keep_recent=1)
        assert n == 6  # 3 eski çağrı × (old+new)
