"""Sistem&Güvenlik otonomi paketi — timed_modes, focus_hours,
disk_free_gb metriği, artımlı/yedek uzak kopya, audit export,
politika değişiklik notları."""
import json
import types
import zipfile

import pytest
from fastapi.testclient import TestClient

import marjio.server.app as srv
from marjio.server import scheduler as sch
from marjio.server.app import app
from marjio.core.settings import SettingsStore


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("marjio.server.app.DATA", tmp_path)
    from marjio.core.journal import Journal
    monkeypatch.setattr(srv, "journal",
                        Journal(tmp_path / "journal.jsonl"))
    monkeypatch.setattr(srv, "settings",
                        SettingsStore(tmp_path / "settings.json"))
    return TestClient(app)


def _fake_env(values=None, stored=None):
    """scheduler'ın bind'lediği store'lar için minimal taklit."""
    vals = values or {}
    st = stored or {}
    settings = types.SimpleNamespace(
        get=lambda g, k, d=None: vals.get(f"{g}.{k}", d),
        stored=lambda g: st.get(g, {}))
    journal = types.SimpleNamespace(append=lambda *a, **k: None)
    reminders = types.SimpleNamespace(notify=lambda *a, **k: None)
    return settings, journal, reminders


class _FakeEngine:
    def __init__(self, mode="kisitli"):
        self.mode = mode
        self.modes = []
        self.overrides = None

    def set_mode(self, m):
        self.mode = getattr(m, "value", m)
        self.modes.append(self.mode)

    def set_approval_overrides(self, ov):
        self.overrides = ov


class TestHmWindow:
    def test_normal_range(self):
        import time as _t
        lt = _t.struct_time((2026, 1, 1, 10, 30, 0, 3, 1, -1))
        assert sch._hm_window("09:00-12:00", lt) is True
        assert sch._hm_window("11:00-12:00", lt) is False

    def test_midnight_wrap(self):
        import time as _t
        lt = _t.struct_time((2026, 1, 1, 23, 30, 0, 3, 1, -1))
        assert sch._hm_window("22:00-08:00", lt) is True
        lt2 = _t.struct_time((2026, 1, 1, 12, 0, 0, 3, 1, -1))
        assert sch._hm_window("22:00-08:00", lt2) is False

    def test_invalid(self):
        assert sch._hm_window("", None) is False
        assert sch._hm_window("bozuk", None) is False


class TestTimedModes:
    def _reset(self):
        sch._TIMED_STATE["active"] = None
        sch._TIMED_STATE["prev"] = None

    def test_window_switches_and_reverts(self, monkeypatch):
        self._reset()
        eng = _FakeEngine("kisitli")
        settings, journal, reminders = _fake_env(
            {"system.timed_modes": [
                {"start": "00:00", "end": "23:59", "mode": "serbest"}]})
        monkeypatch.setattr(sch, "settings", settings)
        monkeypatch.setattr(sch, "engine", eng)
        monkeypatch.setattr(sch, "journal", journal)
        monkeypatch.setattr(sch, "reminders", reminders)
        sch._apply_timed_modes()
        assert eng.mode == "serbest"
        assert sch._TIMED_STATE["active"] == "serbest"
        assert sch._TIMED_STATE["prev"] == "kisitli"
        # Pencere kapanınca geri döner
        settings.get = lambda g, k, d=None: {}
        sch._apply_timed_modes()
        assert eng.mode == "kisitli"
        assert sch._TIMED_STATE["active"] is None
        self._reset()

    def test_invalid_entries_ignored(self, monkeypatch):
        self._reset()
        eng = _FakeEngine("kisitli")
        settings, journal, reminders = _fake_env(
            {"system.timed_modes": [
                {"start": "00:00", "end": "23:59", "mode": "boyle-bir-mod"},
                "metin-degil",
                {"start": "99:99", "end": "01:00", "mode": "serbest"}]})
        monkeypatch.setattr(sch, "settings", settings)
        monkeypatch.setattr(sch, "engine", eng)
        monkeypatch.setattr(sch, "journal", journal)
        monkeypatch.setattr(sch, "reminders", reminders)
        sch._apply_timed_modes()
        assert eng.mode == "kisitli"
        self._reset()


class TestFocusHours:
    def test_enter_and_exit(self, monkeypatch):
        sch._FOCUS_STATE["on"] = False
        eng = _FakeEngine("serbest")
        calls = []
        settings, journal, reminders = _fake_env(
            {"policy.focus_hours": "00:00-23:59"},
            stored={"policy": {"require_approval_write": True}})
        monkeypatch.setattr(sch, "settings", settings)
        monkeypatch.setattr(sch, "engine", eng)
        monkeypatch.setattr(sch, "journal", journal)
        monkeypatch.setattr(sch, "reminders", reminders)
        import marjio.server.modelops as mo
        monkeypatch.setattr(mo, "_apply_settings",
                            lambda g, a: calls.append((g, a)) or [])
        sch._apply_focus_hours()
        assert sch._FOCUS_STATE["on"] is True
        assert eng.overrides is not None
        assert all(v is True for v in eng.overrides.values())
        assert len(eng.overrides) == 5     # _APPROVAL_KEYS'in 5 türü
        # Çıkışta policy ayarları yeniden uygulanır
        settings.get = lambda g, k, d=None: {}
        sch._apply_focus_hours()
        assert sch._FOCUS_STATE["on"] is False
        assert calls and calls[0][0] == "policy"
        sch._FOCUS_STATE["on"] = False


class TestDiskMetric:
    def test_disk_free_gb(self):
        v = sch._rule_metric_value("disk_free_gb", {})
        assert isinstance(v, float) and v > 0

    def test_unknown_metric_still_none(self):
        assert sch._rule_metric_value("yok_boyle", {}) is None


class TestBackupModes:
    def _fake_srv(self, monkeypatch, tmp_path, mode="tam"):
        monkeypatch.setattr(srv, "DATA", tmp_path)
        monkeypatch.setattr(srv, "settings", types.SimpleNamespace(
            get=lambda g, k, d=None: {
                "backup_mode": mode,
                "backup_remote_dir": "",
            }.get(k, d)))

    def test_incremental_second_backup_smaller(self, monkeypatch,
                                               tmp_path):
        from marjio.server.routes import admin as adm
        self._fake_srv(monkeypatch, tmp_path, mode="artimli")
        (tmp_path / "a.txt").write_text("içerik-1", encoding="utf-8")
        (tmp_path / "b.txt").write_text("sabit", encoding="utf-8")
        r1 = adm._backup_zip(tmp_path / "backups" / "b1.zip")
        assert r1["files"] == 2
        # İkinci yedek: yalnızca a.txt değişti
        (tmp_path / "a.txt").write_text("içerik-2-değişti", encoding="utf-8")
        r2 = adm._backup_zip(tmp_path / "backups" / "b2.zip")
        assert r2["files"] == 1
        assert r2["incremental"] is True
        with zipfile.ZipFile(tmp_path / "backups" / "b2.zip") as z:
            names = z.namelist()
        assert "a.txt" in names and "b.txt" not in names

    def test_full_mode_writes_everything(self, monkeypatch, tmp_path):
        from marjio.server.routes import admin as adm
        self._fake_srv(monkeypatch, tmp_path, mode="tam")
        (tmp_path / "a.txt").write_text("1")
        (tmp_path / "b.txt").write_text("2")
        adm._backup_zip(tmp_path / "backups" / "b1.zip")
        r2 = adm._backup_zip(tmp_path / "backups" / "b2.zip")
        assert r2["files"] == 2
        assert r2["incremental"] is False

    def test_remote_copy(self, monkeypatch, tmp_path):
        from marjio.server.routes import admin as adm
        remote = tmp_path / "remote"
        monkeypatch.setattr(srv, "DATA", tmp_path / "data")
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "a.txt").write_text("x")
        monkeypatch.setattr(srv, "settings", types.SimpleNamespace(
            get=lambda g, k, d=None: {
                "backup_mode": "tam",
                "backup_remote_dir": str(remote),
            }.get(k, d)))
        (tmp_path / "backups").mkdir()
        res = adm._backup_zip(tmp_path / "backups" / "b1.zip")
        assert res["remote"] == str(remote)
        assert (remote / "b1.zip").exists()


class TestAuditExport:
    def test_export_filters(self, client):
        srv.journal.append("policy_decision", "test karar",
                           data={"x": 1})
        srv.journal.append("chat", "sohbet mesajı")
        r = client.get("/api/audit/export?days=1&kind=policy_decision")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] and body["count"] == 1
        assert body["entries"][0]["kind"] == "policy_decision"
        # kindsuz: hepsi
        r2 = client.get("/api/audit/export?days=1")
        assert r2.json()["count"] >= 2


class TestPolicyNotes:
    def test_put_policy_returns_effect_notes(self, client):
        r = client.put("/api/settings/policy",
                       json={"require_approval_write": False})
        assert r.status_code == 200
        notes = r.json().get("restart_notes") or []
        assert any("require_approval_write" in n and "kapalı" in n
                   for n in notes)
