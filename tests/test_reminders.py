"""Hatırlatıcı planlayıcı + özel gün takvimi testleri."""

from datetime import date, datetime, timedelta

from marjio.core.reminders import (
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


def test_notification_delete_and_clear(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    a = store.notify("A", "a", kind="test", os_toast=False)
    b = store.notify("B", "b", kind="test", os_toast=False)
    store.mark_all_read()
    c = store.notify("C", "c", kind="test", os_toast=False)
    # tek silme
    assert store.delete_notification(a["id"]) is True
    assert store.delete_notification(a["id"]) is False
    ids = [n["id"] for n in store.notifications()]
    assert a["id"] not in ids and b["id"] in ids and c["id"] in ids
    # read_only temizliği: okunmuşlar gider, okunmamış kalır
    assert store.clear_notifications(read_only=True) == 1
    ids = [n["id"] for n in store.notifications()]
    assert ids == [c["id"]]
    # tamamını temizle
    assert store.clear_notifications() == 1
    assert store.notifications() == []


def test_special_names_cover_aliases():
    names = special_names()
    assert "dini:ramazan_bayrami" in names
    assert "resmi:cumhuriyet_bayrami" in names
    assert special_label("dini:ramazan_bayrami") == "Ramazan Bayramı"


def test_custom_days_merge_and_lookup():
    """takvim.custom_days sağlayıcısı special_days'e karışır ve
    'ozel:<ad>' anahtarıyla çözülür."""
    from marjio.core import reminders as rem
    rem.set_custom_days_source(lambda: [
        {"ad": "Yıldönümü", "tarih": "12-25"},
        {"ad": "TekSefer", "tarih": "2031-06-15"},
        {"ad": "", "tarih": "01-01"},          # boş ad atlanır
        {"ad": "Bozuk", "tarih": "gecersiz"},  # bozuk tarih atlanır
    ])
    try:
        days = special_days(2031)
        custom = [e for e in days if e["kind"] == "ozel"
                  and e["name"].startswith(("Yıl", "Tek"))]
        assert any(e["name"] == "TekSefer" and
                   e["date"] == date(2031, 6, 15) for e in custom)
        assert any(e["name"] == "Yıldönümü" and
                   e["date"] == date(2031, 12, 25) for e in custom)
        # 2030'daki tek seferlik gün 2031'e taşmamalı
        assert not any(e["name"] == "TekSefer"
                       for e in special_days(2032))
        nxt = next_special_date("ozel:yildonumu", date(2031, 1, 1))
        assert nxt == date(2031, 12, 25)
        nxt2 = next_special_date("ozel:teksefer", date(2031, 1, 1))
        assert nxt2 == date(2031, 6, 15)
        assert next_special_date("ozel:olmayan", date(2031, 1, 1)) is None
    finally:
        rem.set_custom_days_source(None)


def test_special_folded_names_fire(tmp_path):
    """ş/ğ/ö/ü/ç içeren gün adları next_fire'da eşleşmeli —
    kanonik 'resmi:yilbasi' gibi anahtarlar tam katlamayla
    karşılaştırılır (eskiden kısmi katlama yüzünden hiç tutmuyordu)."""
    from marjio.core.reminders import norm_special
    store = ReminderStore(tmp_path / "r.json")
    # Yılbaşı: canonical key 'resmi:yilbasi', gün adı 'Yılbaşı'
    r = store.add("yilbasi", {"type": "special",
                              "special": "resmi:yilbasi",
                              "time": "12:00"})
    nf = store.next_fire(r)
    assert nf is not None and (nf.month, nf.day) == (1, 1)
    # Öğretmenler Günü — 'öğretmenler_günü' kısmi katlamada kalırdı
    r2 = store.add("ogretmenler", {"type": "special",
                                   "special": "resmi:ogretmenler_gunu",
                                   "time": "12:00"})
    nf2 = store.next_fire(r2)
    assert nf2 is not None and (nf2.month, nf2.day) == (11, 24)


def test_norm_special_ozel_and_variants():
    """ozel:<ad> ve kısmi katlamalı varyantlar kanonik anahtara
    çözülür; tanımsız ozel reddedilir."""
    from marjio.core import reminders as rem
    rem.set_custom_days_source(lambda: [
        {"ad": "Yıldönümü", "tarih": "12-25"}])
    try:
        assert rem.norm_special("ozel:yildonumu") == \
            "ozel:yildonumu"
        assert rem.norm_special("ozel:Yıldönümü") == \
            "ozel:yildonumu"
        assert rem.norm_special("ozel:olmayan_gun") is None
        # kısmi katlamalı resmi varyant kanonik tam katlamaya döner
        assert rem.norm_special("resmi:yilbaşı") == "resmi:yilbasi"
    finally:
        rem.set_custom_days_source(None)


def test_ozel_special_fires(tmp_path):
    """custom_days'ten gelen 'ozel:' anahtarı next_fire'da çalışır."""
    from marjio.core import reminders as rem
    rem.set_custom_days_source(lambda: [
        {"ad": "Yıldönümü", "tarih": "12-25"}])
    try:
        store = ReminderStore(tmp_path / "r2.json")
        r = store.add("yil", {"type": "special",
                              "special": "ozel:yildonumu",
                              "time": "12:00"})
        nf = store.next_fire(r)
        assert nf is not None and (nf.month, nf.day) == (12, 25)
    finally:
        rem.set_custom_days_source(None)


def test_update_reminder(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    r = store.add("eski metin", {"type": "daily", "time": "08:00"})
    rid = r["id"]
    out = store.update(rid, text="yeni metin",
                       schedule={"type": "weekly", "time": "09:30"})
    assert out["text"] == "yeni metin"
    assert out["schedule"]["time"] == "09:30"
    assert store.update("yok", text="x") is None


def test_notification_set_read(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    n = store.notify("T", "i", kind="test", os_toast=False)
    assert store.set_notification_read(n["id"], True) is True
    assert store.notifications(unread_only=True) == []
    assert store.set_notification_read(n["id"], False) is True
    assert store.notifications(unread_only=True)[0]["id"] == n["id"]
    assert store.set_notification_read("yok", True) is False


# --- bildirimler paneli paketi: sessiz saatler + notify akışı ---

def test_quiet_now_ranges():
    import time as _t
    from marjio.core.reminders import _quiet_now
    noon = _t.struct_time((2026, 1, 1, 12, 0, 0, 3, 1, -1))
    night = _t.struct_time((2026, 1, 1, 23, 30, 0, 3, 1, -1))
    early = _t.struct_time((2026, 1, 1, 7, 0, 0, 3, 1, -1))
    # aynı gün aralığı
    assert _quiet_now(noon, spec="11:00-13:00") is True
    assert _quiet_now(night, spec="11:00-13:00") is False
    # geceyi aşan aralık
    assert _quiet_now(night, spec="22:00-08:00") is True
    assert _quiet_now(early, spec="22:00-08:00") is True
    assert _quiet_now(noon, spec="22:00-08:00") is False
    # boş / geçersiz → sessiz değil
    assert _quiet_now(night, spec="") is False
    assert _quiet_now(night, spec="bogus") is False
    assert _quiet_now(night, spec=None) in (True, False)  # dosya okur, çökmez


def test_notify_quiet_suppresses_os_toast(tmp_path, monkeypatch):
    """Sessiz saatte os_toast=False'a düşer ama akışa yazılmaya devam
    eder; onay bildirimleri muaf."""
    import marjio.core.reminders as rem
    store = rem.ReminderStore(tmp_path / "r.json")
    toasts = []
    monkeypatch.setattr(rem, "_quiet_now", lambda *a, **k: True)
    import marjio.core.notify as _n
    monkeypatch.setattr(_n, "toast", lambda *a, **k: toasts.append(a) or True)
    n = store.notify("T", "i", kind="info")          # quiet → toast yok
    assert toasts == []
    assert store.notifications()[0]["id"] == n["id"]
    store.notify("Onay", "i", kind="approval")        # muaf → toast var
    assert len(toasts) == 1


# --- bildirimler paketi 2: susturma + oto-okundu + kaçan + saatlik ---

def test_muted_patterns(tmp_path, monkeypatch):
    import marjio.core.reminders as rem
    store = rem.ReminderStore(tmp_path / "r.json")
    assert store.mute_pattern("Video hazır") is True
    assert store.mute_pattern("Video hazır") is False   # dup
    assert store.muted_patterns() == ["Video hazır"]
    # eşleşen bildirim akışa yazılır ama muted işaretlenir
    n = store.notify("Video hazır — iş 12", "çıktı", kind="media",
                     os_toast=False)
    assert n.get("muted") == "Video hazır"
    # aynı kalıbı içeren farklı başlık da eşleşir
    n2 = store.notify("Video hazır — iş 99", "x", kind="media",
                      os_toast=False)
    assert n2.get("muted")
    # eşleşmeyen normal kalır
    n3 = store.notify("Tamamen farklı", "x", kind="info",
                      os_toast=False)
    assert "muted" not in n3
    assert store.unmute_pattern("Video hazır") is True
    assert store.unmute_pattern("Video hazır") is False
    n4 = store.notify("Video hazır — iş 5", "y", kind="media",
                      os_toast=False)
    assert "muted" not in n4


def test_auto_read_sweep(tmp_path, monkeypatch):
    import time
    import marjio.core.reminders as rem
    store = rem.ReminderStore(tmp_path / "r.json")
    old = time.time() - 48 * 3600
    # notifications() öncesi doğrudan kayıt enjekte et
    data = store._load()
    data["notifications"] = [
        {"id": "a", "ts": old, "title": "t", "body": "b",
         "kind": "info", "read": False},
        {"id": "b", "ts": old, "title": "t", "body": "b",
         "kind": "approval", "read": False},
        {"id": "c", "ts": time.time(), "title": "t", "body": "b",
         "kind": "info", "read": False},
    ]
    store._save(data)
    monkeypatch.setattr(rem, "_ui_setting",
                        lambda k, d=None: 24 if k == "auto_read_hours" else d)
    ns = store.notifications()
    by_id = {n["id"]: n for n in ns}
    assert by_id["a"]["read"] is True     # eski info → okundu
    assert by_id["b"]["read"] is False    # approval asla
    assert by_id["c"]["read"] is False    # yeni info → bekliyor


def test_notifications_q_filter(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    store.notify("Toplantı hatırlatması", "depoda buluş", kind="reminder",
                 os_toast=False)
    store.notify("Video hazır", "çıktı: E:\out\a.mp4", kind="media",
                 os_toast=False)
    hits = store.notifications(q="toplantı")
    assert len(hits) == 1 and "Toplantı" in hits[0]["title"]
    hits2 = store.notifications(q="E:\out")
    assert len(hits2) == 1 and hits2[0]["kind"] == "media"
    assert store.notifications(q="yok-boyle") == []


def test_missed_once_reminder(tmp_path):
    import time
    store = ReminderStore(tmp_path / "r.json")
    past = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
    r = store.add("kaçan iş", {"type": "once", "date": past,
                             "time": "09:00"})
    missed = store.missed()
    assert any(m["id"] == r["id"] for m in missed)
    # ateşlendiyse missed'den düşer
    store.mark_fired(r["id"])
    # last_fired >= dt → missed değil
    assert not any(m["id"] == r["id"] for m in store.missed())
    # gelecekteki once missed değil
    fut = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
    r2 = store.add("gelecek", {"type": "once", "date": fut,
                             "time": "09:00"})
    assert not any(m["id"] == r2["id"] for m in store.missed())


def test_notifications_hours_buckets(tmp_path):
    import time as _t
    store = ReminderStore(tmp_path / "r.json")
    now = _t.time()
    data = store._load()
    data["notifications"] = [
        {"id": "a", "ts": now - 100, "title": "t", "body": "b",
         "kind": "info", "read": False},
        {"id": "b", "ts": now - 3700, "title": "t", "body": "b",
         "kind": "info", "read": True},
        {"id": "c", "ts": now - 50 * 3600, "title": "t", "body": "b",
         "kind": "info", "read": False},
    ]
    store._save(data)
    h = store.notifications_hours(24)
    assert h["total"] == 2            # 50s önceki pencere dışı
    assert h["buckets"][0] == 1       # bu saat
    assert h["unread"] == 1
