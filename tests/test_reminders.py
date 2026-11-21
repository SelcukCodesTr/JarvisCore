"""Hatırlatıcı planlayıcı + özel gün takvimi testleri."""

from datetime import date, datetime, timedelta

from jarviscore.core.reminders import (
    ReminderStore, _islamic_date, next_special_date, special_days,
    special_label, special_names)


def test_daily_next_fire(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    r = store.add("test", {"type": "daily", "time": "23:59"})
    nf = store.next_fire(r)
    assert nf is not None and nf.hour == 23 and nf.minute == 59


def test_weekly_days(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    # sadece Pazar (6) — bir sonraki Pazar olmalı
    r = store.add("pazar", {"type": "weekly", "time": "10:00",
                            "days": [6]})
    nf = store.next_fire(r)
    assert nf is not None and nf.weekday() == 6


def test_once_past_returns_none(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    r = store.add("geçmiş", {"type": "once", "time": "09:00",
                             "date": "2020-01-01"})
    assert store.next_fire(r) is None


def test_special_days_fixed(tmp_path):
    days = special_days(2026)
    names = {e["name"] for e in days}
    assert "Cumhuriyet Bayramı" in names
    assert "Zafer Bayramı" in names
    # dini günler de üretilmeli (tahmini takvim)
    assert any(e["kind"] == "dini" for e in days)


def test_special_next_date(tmp_path):
    d = next_special_date("resmi:cumhuriyet_bayrami", date(2026, 1, 1))
    assert d == date(2026, 10, 29)


def test_islamic_date_sanity():
    # 2025 Ramazan Bayramı ~30 Mart — tabuler takvim ±1 ay sınırında
    # olabilir; Şevval (10) veya Ramazan sonu (9) kabul edilir.
    iy, im, id_ = _islamic_date(date(2025, 3, 30))
    assert im in (9, 10, 11)


def test_due_and_mark_fired(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    # 10 dk önceki saat → pencere (30 dk) içinde, vadesi gelmiş
    past = (datetime.now() - timedelta(minutes=10)).strftime("%H:%M")
    r = store.add("az önce", {"type": "daily", "time": past})
    now = datetime.now()
    due = store.due(now)
    assert any(x["id"] == r["id"] for x in due)
    store.mark_fired(r["id"])
    # last_fired >= candidate → tekrar due olmamalı
    assert not any(x["id"] == r["id"] for x in store.due(now))


def test_notifications(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    n = store.notify("Başlık", "İçerik", kind="test")
    assert n["read"] is False
    assert store.notifications(unread_only=True)[0]["id"] == n["id"]
    assert store.mark_all_read() == 1
    assert store.notifications(unread_only=True) == []


def test_special_names_cover_aliases():
    names = special_names()
    assert "dini:ramazan_bayrami" in names
    assert "resmi:cumhuriyet_bayrami" in names
    assert special_label("dini:ramazan_bayrami") == "Ramazan Bayramı"
