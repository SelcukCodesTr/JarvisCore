"""Faz Q / Q7 — veri migrasyonu regresyon testleri.

Gerçek ``data/`` dizini asla kullanılmaz: her test tmp_path üzerinde
çalışır.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from jarviscore.core import migrations as m


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    return root


def test_schema_constants_and_steps():
    assert m.SCHEMA_VERSION == 1
    assert m.VERSION_FILE.name == "schema_version"
    assert len(m.MIGRATION_STEPS) >= 2
    assert [v for v, _ in m.MIGRATION_STEPS] == sorted(
        v for v, _ in m.MIGRATION_STEPS)
    assert m.LATEST_VERSION == max(v for v, _ in m.MIGRATION_STEPS)


def test_current_missing_invalid_and_valid(data_dir: Path):
    mig = m.Migrator(data_dir)
    assert mig.current() == 0
    (data_dir / "schema_version").write_text("bozuk\n", encoding="utf-8")
    assert mig.current() == 0
    (data_dir / "schema_version").write_text("2\n", encoding="utf-8")
    assert mig.current() == 2


def test_migrate_applies_steps_once_and_preserves_user_data(data_dir: Path):
    calls: list[tuple[str, int]] = []

    def backup(root: Path, version: int):
        calls.append(("backup", version))
        return str(root / "backup.zip")

    mig = m.Migrator(data_dir, backup_fn=backup)
    first = mig.migrate()
    assert first["from"] == 0
    assert first["to"] == m.LATEST_VERSION
    assert [s["version"] for s in first["steps"]] == [1, 2]
    assert first["backup"].endswith("backup.zip")
    assert (data_dir / "schema_version").read_text().strip() == "2"
    note = json.loads((data_dir / "settings.json").read_text(encoding="utf-8"))
    assert "migrations" in note

    # ikinci çalıştırma: adım yok, yedek yok
    second = mig.migrate()
    assert second["from"] == second["to"] == m.LATEST_VERSION
    assert second["steps"] == []
    assert second["backup"] is None
    assert calls == [("backup", 1), ("backup", 2)]

    # kullanıcı ayarı sonraki migrasyonda korunur
    settings = data_dir / "settings.json"
    payload = json.loads(settings.read_text(encoding="utf-8"))
    payload["system"] = {"user_key": "korunur"}
    payload["migrations"]["custom"] = True
    settings.write_text(json.dumps(payload), encoding="utf-8")
    mig.migrate()
    after = json.loads(settings.read_text(encoding="utf-8"))
    assert after["system"] == {"user_key": "korunur"}
    assert after["migrations"]["custom"] is True


def test_backup_runs_before_each_step(data_dir: Path):
    events: list[str] = []

    def backup(root: Path, version: int):
        marker = (root / "schema_version").exists()
        events.append(f"backup-v{version}-marker={marker}")

    m.Migrator(data_dir, backup_fn=backup).migrate()
    assert events == ["backup-v1-marker=False", "backup-v2-marker=True"]


def test_existing_settings_not_rewritten(data_dir: Path):
    settings = data_dir / "settings.json"
    original = '{"migrations": {"custom": 7}, "system": {"lang": "tr"}}'
    settings.write_text(original, encoding="utf-8")
    m.Migrator(data_dir).migrate()
    assert settings.read_text(encoding="utf-8") == original


def test_failed_step_does_not_bump_version(data_dir: Path, monkeypatch):
    def boom(root: Path) -> None:
        raise OSError("disk dolu")

    monkeypatch.setattr(m, "MIGRATION_STEPS", [(1, m._step_marker),
                                               (2, boom)])
    with pytest.raises(m.MigrationError, match="v2.*başarısız"):
        m.Migrator(data_dir).migrate()
    assert m.Migrator(data_dir).current() == 1


def test_backup_failure_aborts_before_step(data_dir: Path):
    def bad_backup(root: Path, version: int):
        raise OSError("yedeklenemedi")

    with pytest.raises(m.MigrationError, match="yedek alınamadı"):
        m.Migrator(data_dir, backup_fn=bad_backup).migrate()
    assert not (data_dir / "schema_version").exists()


def test_downgrade_detection(data_dir: Path):
    mig = m.Migrator(data_dir)
    assert mig.check_compatible()["ok"] is True
    (data_dir / "schema_version").write_text(
        str(m.LATEST_VERSION + 3) + "\n", encoding="utf-8")
    result = mig.check_compatible()
    assert result["ok"] is False
    assert result["current"] == m.LATEST_VERSION + 3
    assert result["required"] == m.LATEST_VERSION
    assert "downgrade" in result["reason"]
    assert mig.check_compatible(m.LATEST_VERSION + 5)["ok"] is True


def test_startup_helper_swallows_errors(data_dir: Path, monkeypatch):
    missing = data_dir / "yok"
    result = m.migrate(missing)
    assert "error" not in result
    assert result["to"] == m.LATEST_VERSION
    assert missing.is_dir()

    def boom(self):
        raise OSError("başlatma hatası")

    monkeypatch.setattr(m.Migrator, "migrate", boom)
    result = m.migrate(data_dir)
    assert result["error"] and result["steps"] == []
