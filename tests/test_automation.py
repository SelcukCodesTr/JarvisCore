"""Otomasyon/hatırlatıcı entegrasyon testleri — app.py seviyesi.

Kapsam: /hatirlat ayrıştırma (video/zincir/brifing), _fire_reminder
dispatch'i, onay kuyruğu (approve/reject), zamansal hatırlama.
"""

import json
import time

import pytest

import jarviscore.server.app as srv
from jarviscore.core.journal import Journal
from jarviscore.core.memory import MemoryStore
from jarviscore.core.models import ModelInventory
from jarviscore.core.reminders import ReminderStore
from jarviscore.core.workspace import WorkspaceRegistry


@pytest.fixture
def env(tmp_path, monkeypatch):
    """İzole journal/memory/workspace/reminder depoları."""
    srv.journal = Journal(tmp_path / "journal.jsonl")
    srv.memory = MemoryStore(tmp_path / "memory.json")
    srv.workspaces = WorkspaceRegistry(tmp_path / "workspaces.json")
    srv.models = ModelInventory(tmp_path / "models.json")
    srv.reminders = ReminderStore(tmp_path / "reminders.json")
    srv._pending_tools = []
    # A3: _escalation_target gerçek GGUF dosyalarını/preflight'ı okuyordu —
    # test ortamında model kurulumuna bağlı olmasın.
    monkeypatch.setattr(srv.llm, "_preflight",
                        lambda *a, **k: {"ok": True, "need_mb": 0})
    return tmp_path


class TestHatirlatCommand:
    def test_zincir_parses_to_weekly_chain(self, env):
        r = srv._hatirlat_command("Haftalik brifing | zincir 09:00")
        assert "kuruldu" in r["reply"]
        rems = srv.reminders.list()
        assert len(rems) == 1
        sched = rems[0]["schedule"]
        assert sched["type"] == "weekly"
        assert sched["action"] == "chain"
        assert sched["days"] == [0]          # varsayılan Pazartesi
        assert sched["time"] == "09:00"

    def test_zincir_custom_days(self, env):
        srv._hatirlat_command("Ozet | zincir 08:30 pzt,car")
        sched = srv.reminders.list()[0]["schedule"]
        assert sched["days"] == [0, 2]

    def test_video_prompt_with_spaces(self, env):
        srv._hatirlat_command(
            "gece videom | video 03:00 guvesli batimi timelapse")
        sched = srv.reminders.list()[0]["schedule"]
        assert sched["action"] == "video"
        assert sched["prompt"] == "guvesli batimi timelapse"
        assert sched["type"] == "daily"

    def test_brifing_still_works(self, env):
        srv._hatirlat_command("Sabah ozeti | brifing 08:00")
        sched = srv.reminders.list()[0]["schedule"]
        assert sched.get("briefing") is True


class TestFireReminder:
    def test_chain_fires_notification(self, env):
        rem = {"id": "t1", "text": "haftalik",
               "schedule": {"type": "weekly", "time": "09:00",
                            "days": [0], "action": "chain"}}
        srv._fire_reminder(rem)
        notes = srv.reminders.notifications()
        assert any("zincir" in n["title"].lower() or
                   "brifing" in n["title"].lower() for n in notes)

    def test_video_dispatch_calls_media(self, env, monkeypatch):
        calls = []

        class _Media:
            def generate_video(self, prompt):
                calls.append(prompt)
                return {"ok": True, "job_id": "j1"}

        monkeypatch.setattr(srv, "media", _Media())
        rem = {"id": "t2", "text": "video",
               "schedule": {"type": "daily", "time": "03:00",
                            "action": "video",
                            "prompt": "guvenli batimi"}}
        srv._fire_reminder(rem)
        # _fire_video_action arka plan thread'i — çağrı + notify yazımı
        # bitene kadar bekle (Windows'ta tmp dosya kilidi çakışmasın)
        for _ in range(100):
            if calls and srv.reminders.notifications():
                break
            time.sleep(0.05)
        time.sleep(0.1)
        assert calls == ["guvenli batimi"]

    def test_plain_reminder_notifies(self, env):
        rem = {"id": "t3", "text": "sutu al",
               "schedule": {"type": "daily", "time": "09:00"}}
        srv._fire_reminder(rem)
        notes = srv.reminders.notifications()
        assert any("sutu al" in n["body"] for n in notes)


class TestPendingApproval:
    def test_reminder_approve_adds_to_store(self, env):
        srv._pending_tools.append({
            "kind": "reminder",
            "spec": {"text": "test hatirlatma",
                     "schedule": {"type": "daily", "time": "10:00"}},
        })
        out = srv._approve_pending()
        assert "Hatırlatma kuruldu" in out
        assert len(srv.reminders.list()) == 1
        assert srv._pending_tools == []

    def test_reject_clears_queue(self, env):
        srv._pending_tools.extend([
            {"kind": "reminder", "spec": {"text": "a",
             "schedule": {"type": "daily", "time": "10:00"}}},
            {"kind": "reminder", "spec": {"text": "b",
             "schedule": {"type": "daily", "time": "11:00"}}},
        ])
        out = srv._reject_pending()
        assert "2 bekleyen" in out
        assert srv.reminders.list() == []
        assert srv._pending_tools == []

    def test_pending_summary_shape(self, env):
        srv._pending_tools.append({
            "kind": "reminder",
            "spec": {"text": "toplanti", "schedule": {}}})
        summary = srv._pending_summary()
        assert summary[0]["kind"] == "reminder"
        assert "toplanti" in summary[0]["desc"]


class TestModelRouting:
    """_route_model (auto_route) + _escalation_target davranışı."""

    GB = 1024 ** 3

    def _add(self, name, profile, size_mb=0, enabled=True, backend="gguf"):
        rec = srv.models.add(name, rf"C:\models\{name}.gguf",
                             size_bytes=size_mb * 1024 * 1024,
                             backend=backend)
        recs = srv.models._load()
        for r in recs:
            if r["id"] == rec.id:
                r["profile"] = profile
                r["enabled"] = enabled
        srv.models._save(recs)
        return rec

    def test_code_message_prefers_coder(self, env):
        coder = self._add("Qwen3-Coder-30B", "dengeli", 19000)
        self._add("Ornith-1.5-122B", "derin", 50000)
        m = srv._route_model("python'da bu fonksiyonu debug et")
        assert m is not None and m.id == coder.id

    def test_deep_message_prefers_derin_profile(self, env):
        self._add("Qwen3-Coder-30B", "dengeli", 19000)
        deep = self._add("Ornith-1.5-122B", "derin", 50000)
        m = srv._route_model("bunu derinlemesine analiz et")
        assert m is not None and m.id == deep.id

    def test_casual_message_picks_light_not_derin(self, env):
        hizli = self._add("Kucuk-4B", "hizli", 3000)
        self._add("Ornith-1.5-122B", "derin", 50000)
        self._add("Orta-14B", "dengeli", 10000)
        m = srv._route_model("merhaba nasilsin")
        assert m is not None and m.id == hizli.id

    def test_no_models_returns_none(self, env):
        assert srv._route_model("merhaba") is None

    def test_disabled_models_excluded(self, env):
        self._add("Kapali-Model", "hizli", 3000, enabled=False)
        assert srv._route_model("merhaba") is None

    def test_escalation_prefers_derin_profile(self, env):
        fast = self._add("Hizli-4B", "hizli", 3000)
        deep = self._add("Ornith-1.5-122B", "derin", 50000)
        target = srv._escalation_target(fast)
        assert target is not None and target.id == deep.id

    def test_escalation_falls_back_to_other_gguf(self, env):
        fast = self._add("Hizli-4B", "hizli", 3000)
        other = self._add("Baska-14B", "dengeli", 12000)
        target = srv._escalation_target(fast)
        assert target is not None and target.id == other.id

    def test_escalation_none_when_alone(self, env):
        fast = self._add("Tek-Model", "hizli", 3000)
        assert srv._escalation_target(fast) is None


class TestCustomToolDispatch:
    """custom:<ad> → run_command genişlemesi (gerçek entegrasyon)."""

    @pytest.fixture
    def ct(self, tmp_path, monkeypatch):
        from jarviscore.core import customtools
        monkeypatch.setattr(customtools, "STORE",
                            tmp_path / "custom_tools.json")
        return customtools

    def test_custom_tool_executes_via_run_command(self, env, ct):
        ct.add("selam", "echo {args} --custom-ok")
        out = srv._dispatch_intent(
            {"tool": "custom:selam", "args": "dunya"})
        assert "custom-ok" in out["reply"]
        assert "dunya" in out["reply"]

    def test_custom_tool_missing(self, env, ct):
        out = srv._dispatch_intent({"tool": "custom:yok-boyle"})
        assert "bulunamadı" in out["reply"].lower()

    def test_custom_tool_disabled_rejected(self, env, ct):
        t = ct.add("kapali", "echo x")["tool"]
        ct.set_enabled(t["id"], False)
        out = srv._dispatch_intent({"tool": "custom:kapali"})
        assert "devre dışı" in out["reply"]

    def test_find_normalizes_names(self, env, ct):
        ct.add("Benim Aracim", "echo hi")
        assert ct.find("benim-aracim") is not None
        assert ct.find("BENIM_ARACIM") is not None
        assert ct.find("yok") is None


class TestPlanner:
    def test_bullet_list_splits(self):
        from jarviscore.core import planner
        steps = planner.split_steps("- oku a.txt\n- b.txt yaz\n- listele")
        assert steps == ["oku a.txt", "b.txt yaz", "listele"]

    def test_seq_connectors_split(self):
        from jarviscore.core import planner
        steps = planner.split_steps("önce git status çalıştır sonra log göster")
        assert len(steps) == 2
        assert "git status" in steps[0]

    def test_single_step_not_plan(self):
        from jarviscore.core import planner
        assert planner.split_steps("merhaba nasılsın") == ["merhaba nasılsın"]

    def test_run_plan_none_for_conversation(self, env):
        #Hiçbiri araç niyetine çevrilemeyen "plan" → None (sohbete düşer)
        assert srv._run_plan("önce kahvaltı yap sonra işe git") is None

    def test_run_plan_executes_steps(self, env, tmp_path):
        f = tmp_path / "not.txt"
        f.write_text("içerik", encoding="utf-8")
        out = srv._run_plan(f"{f} oku sonra {tmp_path} klasörünü listele")
        assert out is not None
        assert out["plan"]["steps"] >= 2
        assert "Plan" in out["reply"]

    def test_run_plan_model_step_fallback(self, env, tmp_path, monkeypatch):
        # Kuralın tanımadığı adım → _chat_impl (model ajanı) çağrılır
        calls = []

        def fake_chat(body, on_delta=None):
            calls.append(body.message)
            return {"reply": "model yanıtı: " + body.message[:30]}

        monkeypatch.setattr(srv, "_chat_impl", fake_chat)
        f = tmp_path / "a.txt"
        f.write_text("x", encoding="utf-8")
        out = srv._run_plan(f"{f} oku sonra bana hayatın anlamını anlat",
                            force=True)
        assert out is not None
        assert out["plan"]["model_steps"] == 1
        assert any("hayatın anlamını" in c for c in calls)
        assert "🤖" in out["reply"]


class TestTemporalRecall:
    def _seed(self, path, entries):
        with open(path, "a", encoding="utf-8") as f:
            for ts, kind, summary in entries:
                f.write(json.dumps({"ts": ts, "kind": kind,
                                    "actor": "t", "summary": summary,
                                    "data": {}, "entry_id": "x"}) + "\n")

    def test_yesterday_question(self, env):
        now = time.time()
        day_start = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
        self._seed(env / "journal.jsonl", [
            (day_start - 3600, "file_change", "dun dosya degisti"),
            (now - 60, "chat", "bugun mesaj"),
        ])
        r = srv._temporal_recall("dun ne yaptin?")
        assert r is not None
        assert "dün" in r["reply"].lower() or "Dün" in r["reply"]
        assert "dosya" in r["reply"]

    def test_unrelated_question_returns_none(self, env):
        assert srv._temporal_recall("hava nasil?") is None
        assert srv._temporal_recall("python nedir?") is None

    def test_today_counts(self, env):
        now = time.time()
        self._seed(env / "journal.jsonl", [
            (now - 10, "chat", "mesaj1"),
            (now - 5, "chat", "mesaj2"),
        ])
        r = srv._temporal_recall("bugun neler oldu")
        assert r is not None
        assert "2" in r["reply"]
