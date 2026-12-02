"""Faz I (I1–I6) regresyon testleri.

Kapsam:
 I1 erken başarı yasağı (pending_approval)
 I2 hatırlatıcı şikayet/soru yanlış pozitifi
 I3 göreli zaman + akşam/sabah/öğle tetikleyicileri
 I4 hatırlatma dedup + metinle güncelle/iptal
 I5 tek seferlik veri temizliği
 I6 onay yığını koruması
"""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from marjio.core.intent import (
    APPROVAL, BACKFILL_PENDING, COMPLAINT, MULTILINE, QUESTION,
    SHOW_SETTINGS, classify,
)
from marjio.core.orchestrator import (
    TOOL_CONTRACT, rule_intent, verify_claims,
)
from marjio.core.reminders import (
    ReminderStore, _norm_reminder_text, _schedule_key,
)


# ---------------------------------------------------------------------------
# I1 — erken başarı yasağı
# ---------------------------------------------------------------------------

class TestI1PrematureSuccessBan:
    def test_contract_declares_pending_approval_ban(self):
        assert "pending_approval" in TOOL_CONTRACT
        assert "onayınızı bekliyor" in TOOL_CONTRACT
        assert "kuruldu" in TOOL_CONTRACT

    def test_verify_claims_flags_completion_claim_when_pending(self):
        warns = verify_claims(
            "Hatırlatma kuruldu: her sabah özet.",
            ["schedule_reminder"],
            pending_tools=[{"kind": "reminder", "spec": {}}],
        )
        assert any("bekleyen onay" in w and "kuruldu" in w for w in warns)

    @pytest.mark.parametrize("claim", [
        "Hatırlatma eklendi.",
        "Ayar güncellendi.",
        "Görev iptal edildi.",
        "Otomasyon ayarlandı.",
    ])
    def test_verify_claims_flags_other_completion_verbs(self, claim):
        warns = verify_claims(claim, [],
                              pending_tools=[{"kind": "reminder"}])
        assert any("bekleyen onay" in w for w in warns)

    def test_verify_claims_accepts_awaiting_approval_wording(self):
        warns = verify_claims(
            "Öneriyi gönderdim, onayınızı bekliyor.", [],
            pending_tools=[{"kind": "reminder"}])
        assert not any("bekleyen onay" in w for w in warns)

    def test_backward_compatible_signature(self):
        # Eski çağrı biçimi (pending_tools yok) çalışmaya devam etmeli.
        assert verify_claims("Dosyayı oluşturdum.", ["write_file"]) == []
        assert any("araç" in w for w in verify_claims("Dosyayı oluşturdum.",
                                                      []))

    def test_impl_call_site_passes_pending_tools(self):
        pkg = (Path(__file__).resolve().parents[1]
               / "src/marjio/server/routes/chat")
        # verify_claims çağrısı C6'da _impl_finish'e taşındı — paket
        # genelinde ara (impl veya alt modüllerden biri).
        src = "".join(f.read_text(encoding="utf-8")
                      for f in pkg.glob("_impl*.py"))
        assert "pending_tools=list(_pending_tools)" in src


# ---------------------------------------------------------------------------
# I2 — şikayet/soru yanlış pozitifi
# ---------------------------------------------------------------------------

class TestI2ReminderFalsePositive:
    @pytest.mark.parametrize("msg", [
        "hatırlatıcı çalışmadı",
        "hatırlatıcı gelmedi, niye olmadı?",
        "hatırlatıcı neden 1 gün sonraya yapıldı?",
        "bildirim çalışmıyor, neden gelmedi?",
        "otomasyon 8'de niye çalışmadı?",
    ])
    def test_complaint_does_not_schedule(self, msg):
        assert rule_intent(msg) is None

    @pytest.mark.parametrize("msg", [
        "her sabah saat 8'de bana su içmeyi hatırlat",
        "pazartesi günleri bana su içmeyi hatırlat",
        "her gün 08:00'de günün özetini gönder",
        "bir kez 2025-12-31 tarihinde parti hatırlat",
        "ramazan bayramında bana bildir",
    ])
    def test_real_reminders_still_schedule(self, msg):
        assert rule_intent(msg)["tool"] == "schedule_reminder"

    def test_contract_mentions_complaint_rule(self):
        assert "ŞİKAYET/SORU" in TOOL_CONTRACT

    def test_complaint_intents(self):
        assert classify("hatırlatıcı çalışmadı") == COMPLAINT
        assert classify("hatırlatıcı neden gelmedi") == COMPLAINT

    def test_question_intent(self):
        assert classify("hatırlatıcı niye 1 gün sonraya yapıldı?") == QUESTION

    def test_fallback_not_broken(self):
        assert classify("merhaba") == "fallback"
        assert classify("calismiyor, bug var") == "debug"


# ---------------------------------------------------------------------------
# I3 — göreli zaman
# ---------------------------------------------------------------------------

class TestI3RelativeTime:
    def test_dakika_sonra(self):
        before = datetime.now() + timedelta(minutes=4)
        i = rule_intent("5 dakika sonra su içmeyi hatırlat")
        after = datetime.now() + timedelta(minutes=6)
        assert i["tool"] == "schedule_reminder"
        assert i["type"] == "once"
        assert before.strftime("%Y-%m-%d") <= i["date"] <= after.strftime(
            "%Y-%m-%d")
        dt = datetime.strptime(f"{i['date']} {i['time']}", "%Y-%m-%d %H:%M")
        assert before <= dt <= after
        assert "5 dakika" not in i["text"]
        assert "su" in i["text"]

    def test_saat_sonra(self):
        before = datetime.now() + timedelta(hours=1, minutes=59)
        i = rule_intent("2 saat sonra raporu hatırlat")
        after = datetime.now() + timedelta(hours=2, minutes=1)
        assert i["type"] == "once"
        dt = datetime.strptime(f"{i['date']} {i['time']}", "%Y-%m-%d %H:%M")
        assert before <= dt <= after

    @pytest.mark.parametrize("msg,hint", [
        ("akşam 20:00 bana hatırlat", "20:00"),
        ("sabah 08:30 bana hatırlat", "08:30"),
        ("öğle bana raporu hatırlat", "12:00"),
    ])
    def test_daypart_triggers(self, msg, hint):
        i = rule_intent(msg)
        assert i["tool"] == "schedule_reminder"
        assert i["time"] == hint

    def test_past_once_still_none(self, tmp_path):
        # next_fire davranışı değişmemeli (test_reminders.py L26-30).
        store = ReminderStore(tmp_path / "r.json")
        r = store.add("geçmiş", {"type": "once", "time": "09:00",
                                 "date": "2020-01-01"})
        assert store.next_fire(r) is None


@pytest.fixture
def srv_env(tmp_path, monkeypatch):
    """app namespace izole depoları + pending kuyruğu."""
    import marjio.server.app as srv
    from marjio.core.journal import Journal

    monkeypatch.setattr(srv, "journal", Journal(tmp_path / "journal.jsonl"))
    monkeypatch.setattr(srv, "reminders",
                        ReminderStore(tmp_path / "reminders.json"))
    monkeypatch.setattr(srv, "_pending_tools", [])
    return srv


class TestI3ChatHandler:
    def test_relative_once_accepted_without_date(self, srv_env):
        srv = srv_env
        r = srv._schedule_reminder_intent(
            {"type": "once", "text": "5 dakika sonra su iç"})
        assert "tarih gerekli" not in r["reply"]
        assert "hesaplanamadı" not in r["reply"]
        pend = [p for p in srv._pending_tools if p.get("kind") == "reminder"]
        assert len(pend) == 1
        sched = pend[0]["spec"]["schedule"]
        assert sched["type"] == "once"
        assert datetime.strptime(sched["date"], "%Y-%m-%d")
        assert re_match_hm(sched["time"])

    def test_probe_does_not_create_or_delete_real_reminder(self, srv_env):
        srv = srv_env
        existing = srv.reminders.add("korunacak",
                                     {"type": "daily", "time": "08:00"})
        srv._schedule_reminder_intent({"type": "daily", "text": "korunacak",
                                       "time": "08:00"})
        assert [r["id"] for r in srv.reminders.list()] == [existing["id"]]

    def test_when_helper(self, srv_env):
        srv = srv_env
        future = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        assert srv._reminder_when(
            {"type": "once", "date": future, "time": "10:30"}, None
        ) == f"{future[8:10]}.{future[5:7]}.{future[:4]} 10:30"
        assert srv._reminder_when(
            {"type": "once", "date": "2020-01-01", "time": "10:30"}, None
        ) == "?"
        nf = datetime(2030, 1, 1, 9, 0)
        assert srv._reminder_when({}, nf) == "01.01.2030 09:00"


def re_match_hm(value):
    import re
    return bool(re.match(r"^\d{2}:\d{2}$", value))


# ---------------------------------------------------------------------------
# I4 — dedup + metinle güncelle/iptal
# ---------------------------------------------------------------------------

class TestI4Dedup:
    def test_identical_add_is_deduped(self, tmp_path):
        store = ReminderStore(tmp_path / "r.json")
        a = store.add("Her sabah özet", {"type": "daily", "time": "08:00"})
        b = store.add("her   sabah özet", {"time": "08:00",
                                          "type": "daily"})
        assert b["id"] == a["id"]
        assert b.get("deduped") is True
        assert len(store.list()) == 1

    def test_different_schedule_not_deduped(self, tmp_path):
        store = ReminderStore(tmp_path / "r.json")
        a = store.add("özet", {"type": "daily", "time": "08:00"})
        b = store.add("özet", {"type": "daily", "time": "09:00"})
        assert b["id"] != a["id"]
        assert len(store.list()) == 2

    def test_disabled_entry_not_deduped(self, tmp_path):
        store = ReminderStore(tmp_path / "r.json")
        a = store.add("özet", {"type": "daily", "time": "08:00"},
                      enabled=False)
        b = store.add("özet", {"type": "daily", "time": "08:00"})
        assert b["id"] != a["id"]

    def test_canonical_schedule_key(self):
        assert _schedule_key({"type": "weekly", "time": "09:00",
                              "days": [0, 2]}) == _schedule_key(
            {"days": [2, 0], "time": "09:00", "type": "weekly"})

    def test_normalize_text(self):
        assert _norm_reminder_text("  Her   SABAH Özet ") == "her sabah ozet"

    def test_update_and_cancel_by_text(self, tmp_path):
        store = ReminderStore(tmp_path / "r.json")
        store.add("her sabah özet", {"type": "daily", "time": "08:00"})
        assert store.find_by_text("Her Sabah Özet") is not None
        out = store.update_by_text(
            "her sabah özet", schedule={"type": "daily", "time": "09:30"})
        assert out["schedule"]["time"] == "09:30"
        assert store.list()[0]["schedule"]["time"] == "09:30"
        assert store.cancel_by_text("her sabah ÖZET") is not None
        assert store.list() == []
        assert store.update_by_text("yok", new_text="x") is None
        assert store.cancel_by_text("yok") is None


class TestI4ChatWiring:
    def test_slash_command_cancel_by_text(self, srv_env):
        srv = srv_env
        srv.reminders.add("her sabah özet",
                          {"type": "daily", "time": "08:00"})
        out = srv._hatirlat_command("her sabah özet hatırlatıcısını iptal et")
        assert "iptal edildi" in out["reply"].lower()
        assert srv.reminders.list() == []

    def test_schedule_intent_cancel_by_text(self, srv_env):
        srv = srv_env
        srv.reminders.add("her sabah özet",
                          {"type": "daily", "time": "08:00"})
        out = srv._schedule_reminder_intent(
            {"type": "daily", "text": "her sabah özet hatırlatıcısını sil"})
        assert "iptal edildi" in out["reply"].lower()
        assert srv._pending_tools == []
        assert srv.reminders.list() == []

    def test_slash_command_update_by_text(self, srv_env):
        srv = srv_env
        srv.reminders.add("her sabah özet",
                          {"type": "daily", "time": "08:00"})
        out = srv._hatirlat_command(
            "her sabah özet hatırlatıcısını 09:30'a güncelle")
        assert "güncellendi" in out["reply"].lower()
        assert srv.reminders.list()[0]["schedule"]["time"] == "09:30"

    def test_normal_creation_with_sil_verb_not_treated_as_cancel(self,
                                                                 srv_env):
        srv = srv_env
        srv._pending_tools.clear()
        out = srv._schedule_reminder_intent(
            {"type": "daily", "text": "dosyaları silmeyi hatırlat"})
        assert "iptal edildi" not in out["reply"].lower()
        assert any(p.get("kind") == "reminder" for p in srv._pending_tools)

    def test_slash_command_dedup_reply(self, srv_env):
        srv = srv_env
        srv._hatirlat_command("Özet | gunluk 08:00")
        out = srv._hatirlat_command("Özet | gunluk 08:00")
        assert out.get("deduped") is True
        assert "zaten kurulu" in out["reply"]
        assert len(srv.reminders.list()) == 1


# ---------------------------------------------------------------------------
# I5 — veri temizliği
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def reminders_data():
    """I5 temizliğinin sonucu, canlı kullanıcı verisinden bağımsız fixture.

    `data/reminders.json` kullanıcı tarafından değiştirilebilir (AGENTS.md:
    kullanıcı verisi değiştirilemez); bu yüzden test, temizlik anındaki
    anlık görüntüyü `tests/fixtures/reminders_i5.json`'den okur.
    """
    root = Path(__file__).resolve().parents[1]
    p = Path(__file__).parent / "fixtures" / "reminders_i5.json"
    return json.loads(p.read_text(encoding="utf-8")), root


class TestI5DataCleanup:
    def test_backup_exists(self, reminders_data):
        _, root = reminders_data
        bak = root / "data" / "reminders.json.bak"
        if not bak.exists():
            # Kullanıcı hatırlatmaları bilerek sildiyse .bak da gider —
            # fixture anlık görüntüsü (reminders_i5.json) kanıt olarak
            # kalıcıdır, canlı dosya kullanıcı verisidir.
            pytest.skip("reminders.json.bak kullanıcı tarafından silindi")
        assert bak.exists()

    def test_reminder_count_and_notifications_intact(self, reminders_data):
        d, _ = reminders_data
        assert len(d["reminders"]) == 9
        assert len(d["notifications"]) == 300

    def test_duplicates_removed_keeping_oldest(self, reminders_data):
        d, _ = reminders_data
        ids = {r["id"] for r in d["reminders"]}
        # en eski girdiler korundu
        assert {"60583408d0", "ed94caea8a", "401f542b45", "b84864ee9b",
                "ee95698d95", "2d588b4e9f", "c18bf6d19a"} <= ids
        # yinelenenler gitti
        assert not ({"6f104c1ec9", "357227e663", "3ff43f73fd",
                     "012636aebc", "dbb3472db7", "167bff0057",
                     "2493472939", "aa41bcdf22"} & ids)
        # şikayet/test artifact'leri gitti
        assert not ({"467a5f8cc1", "1245a4edfe", "b371de7ea3"} & ids)

    def test_json_valid_and_unique(self, reminders_data):
        d, _ = reminders_data
        keys = [(r["text"], _schedule_key(r["schedule"]))
                for r in d["reminders"]]
        assert len(keys) == len(set(keys))


# ---------------------------------------------------------------------------
# I6 — onay yığını
# ---------------------------------------------------------------------------

class TestI6ApprovalPileup:
    def test_contract_declares_pileup_rule(self):
        assert "ONAY YIĞINI" in TOOL_CONTRACT
        assert "HİÇBİR" in TOOL_CONTRACT

    def test_chat_impl_short_circuits_at_two_pending(self, srv_env,
                                                     monkeypatch):
        import marjio.server.app as srv
        from marjio.server.app import ChatIn

        called = []

        def forbidden_status(*a, **k):
            called.append(True)
            raise AssertionError("model cagirilmamali")

        monkeypatch.setattr(srv.llm, "status", forbidden_status)
        srv._pending_tools.extend([
            {"kind": "reminder", "spec": {}},
            {"kind": "reminder", "spec": {}},
        ])
        out = srv._chat_impl(ChatIn(message="c", conversation_id=None))
        assert called == []
        assert out["backend"] == "approval-pileup-guard"
        assert out["llm"] is False
        assert "/onay" in out["reply"]
        assert "```tool" not in out["reply"]
        assert out["pending_count"] == 2

    def test_single_pending_does_not_short_circuit(self, srv_env,
                                                    monkeypatch):
        import marjio.server.app as srv
        from marjio.server.app import ChatIn

        class _ReachedModelPath(Exception):
            pass

        called = []

        def status_probe(*a, **k):
            called.append(True)
            raise _ReachedModelPath()

        monkeypatch.setattr(srv.llm, "status", status_probe)
        srv._pending_tools.append({"kind": "reminder", "spec": {}})
        # 1 bekleyen işlem guard'ı tetiklemez — model yoluna girildiği
        # için sentinel exception yükselir (gerçek model çağrılmaz).
        # Not: "merhaba" artık greeting_info kuralına düşer (model
        # çağrılmaz); model yolunu test için kural-dışı mesaj gerekir.
        with pytest.raises(_ReachedModelPath):
            srv._chat_impl(ChatIn(message="bana bir hikaye anlat",
                                  conversation_id=None))
        assert called
