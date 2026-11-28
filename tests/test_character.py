"""Karakter ilerleme sistemi testleri — XP/level/form/diretif."""

import pytest

from marjio.core import character as ch


@pytest.fixture(autouse=True)
def _tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(ch, "_FILE", tmp_path / "character.json")
    yield


def test_fresh_state_is_toz():
    st = ch.status()
    assert st["level"] == "Toz"
    assert st["xp"] == 0
    assert st["form"] == 100
    assert st["next_level"] == "Çırak"


def test_turn_awards_xp_and_form():
    r = ch.turn("ok", tools_used=True)
    assert r["xp"] == 5 and r["form"] == 100  # +5 form tavan
    st = ch.level_info()
    assert st["events"]["turn_ok"] == 1


def test_bad_turn_no_xp_form_drop():
    r = ch.turn("bad")
    assert r["xp"] == 0 and r["form"] == 85
    r2 = ch.turn("warn")
    assert r2["xp"] == 1 and r2["form"] == 80


def test_level_up_detected():
    # Çırak eşiği 60 — turn_ok tools'lu 5 XP → 12 tur
    leveled = None
    for _ in range(12):
        leveled = ch.turn("ok", tools_used=True).get("leveled") or leveled
    assert leveled == "Çırak"
    assert ch.level_info()["level"] == "Çırak"


def test_daily_cap():
    # Günlük tavan 200 — test_green 40'ar XP, 6 tane 240 olurdu
    for _ in range(6):
        ch.award("test_green", 40)
    st = ch.level_info()
    assert st["day_xp"] == 200
    assert st["xp"] == 200  # tavan kırptı


def test_form_floor_and_recovery():
    for _ in range(10):
        ch.award("x", 0, form_delta=-15)
    assert ch.level_info()["form"] == 0  # taban
    ch.turn("ok")
    assert ch.level_info()["form"] == 5  # +5


def test_directive_reflects_level_and_form():
    d = ch.directive()
    assert "KARAKTER" in d and "Toz" in d
    for _ in range(8):
        ch.award("x", 0, form_delta=-15)
    d2 = ch.directive()
    assert "formun düşük" in d2.lower() or "Formun düşük" in d2


def test_recent_kept_bounded():
    for i in range(50):
        ch.award("spam", 1, label=f"e{i}")
    rec = ch.level_info()["recent"]
    assert len(rec) == ch._RECENT_MAX


def test_status_has_ladder():
    st = ch.status()
    assert [l["name"] for l in st["ladder"]] == \
        ["Toz", "Çırak", "Usta", "Mimar", "Efsane"]
    assert st["max_level"] == "Efsane"


def test_feature_gate_levels():
    # varsayılan değer her seviyede serbest
    assert ch.feature_gate("ui.theme", "dark", level_idx=0,
                           default="dark") is None
    # özel değer min seviyeyi ister
    assert ch.feature_gate("ui.theme", "light", level_idx=0,
                           default="dark") == "Çırak"
    assert ch.feature_gate("ui.theme", "light", level_idx=1,
                           default="dark") is None
    assert ch.feature_gate("ui.accent_color", "#ff0000", level_idx=1,
                           default="") == "Usta"
    assert ch.feature_gate("ui.accent_color", "#ff0000", level_idx=2,
                           default="") is None
    assert ch.feature_gate("ui.density", "kompakt", level_idx=2,
                           default="rahat") == "Mimar"
    # kapısız anahtarlar ve bilinmeyen gruplar serbest
    assert ch.feature_gate("ui.font_scale", 1.5, level_idx=0) is None
    assert ch.feature_gate("models.temperature", 0.9, level_idx=0) is None


def test_feature_gates_in_status():
    st = ch.status()
    gates = {g["key"]: g for g in st["gates"]}
    assert gates["ui.theme"]["min_level"] == "Çırak"
    assert gates["ui.theme"]["locked"] is True      # Toz
    assert gates["ui.accent_color"]["min_level"] == "Usta"
    assert gates["ui.density"]["min_level"] == "Mimar"


def test_achievements_auto_level_unlock():
    st = ch.status()
    ach = {a["id"]: a for a in st["achievements"]}
    assert ach["level_cirak"]["unlocked"] is False   # Toz
    ch.award("seed", 60)                            # Çırak eşiği
    ach2 = {a["id"]: a for a in ch.status()["achievements"]}
    assert ach2["level_cirak"]["unlocked"] is True
    assert ach2["level_usta"]["unlocked"] is False


def test_achievements_auto_event_count():
    for _ in range(50):
        ch.award("turn_ok", 1)
    ach = {a["id"]: a for a in ch.status()["achievements"]}
    assert ach["turns_50"]["unlocked"] is True


def test_achieve_explicit_once():
    assert ch.achieve("first_worktree", label="deneme") is True
    assert ch.achieve("first_worktree") is False      # tekrar açılmaz
    a = [x for x in ch.status()["achievements"]
         if x["id"] == "first_worktree"][0]
    assert a["unlocked"] and a["ts"]


def test_achieve_rejects_auto_and_unknown():
    assert ch.achieve("level_cirak") is False        # auto rozet
    assert ch.achieve("boyle_bir_sey_yok") is False
