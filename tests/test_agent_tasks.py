"""Zamanlanmış ajan görevi testleri."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarviscore.server import app


def _pending():
    return [k for k in app._pending_tools if k.get("kind") == "reminder"]


def setup_function():
    app._pending_tools = [k for k in app._pending_tools
                          if k.get("kind") != "reminder"]


def test_agent_intent_once():
    r = app._schedule_reminder_intent(
        {"type": "agent", "text": "sistemi kontrol et",
         "date": "2030-01-01"})
    assert "onay" in r["reply"].lower() or "hatırlatma" in r["reply"].lower()
    pend = _pending()
    assert pend, "onay kuyruğuna düşmedi"
    sched = pend[-1]["spec"]["schedule"]
    assert sched["action"] == "agent"
    assert sched["type"] == "once"
    assert sched["prompt"] == "sistemi kontrol et"


def test_agent_intent_daily_default():
    r = app._schedule_reminder_intent(
        {"type": "gorev", "text": "her sabah özet"})
    pend = _pending()
    sched = pend[-1]["spec"]["schedule"]
    assert sched["action"] == "agent" and sched["type"] == "daily"


def test_agent_intent_weekly_days():
    app._schedule_reminder_intent(
        {"type": "agent", "text": "haftalık rapor", "days": "1,3,5"})
    sched = _pending()[-1]["spec"]["schedule"]
    assert sched["type"] == "weekly" and sched["days"] == [1, 3, 5]


def test_agent_intent_requires_text():
    r = app._schedule_reminder_intent({"type": "agent", "text": " "})
    assert "eksik" in r["reply"].lower()
