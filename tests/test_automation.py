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
