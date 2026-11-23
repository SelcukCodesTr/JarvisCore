"""BFCL profil eşleştirme + routing skor entegrasyonu."""
from jarviscore.core import routing as R


def test_tool_category_mapping():
    assert R.tool_category("write_file") == "code"
    assert R.tool_category("apply_patch") == "code"
    assert R.tool_category("search_web") == "light"
    assert R.tool_category("analyze_data") == "deep"
    assert R.tool_category("generate_image") == "vision"
    assert R.tool_category("mystery_tool") == "default"


def test_derive_profiles_single_and_list():
    rec = {"model": "m1", "tool_stats": {
        "write_file": {"ok": 8, "total": 10},
        "search_web": {"ok": 1, "total": 5},
        "broken": "not-a-dict",
    }}
    p = R.derive_profiles(rec)
    assert p["m1"]["code"] == 0.8
    assert p["m1"]["light"] == 0.2
    assert p["m1"]["deep"] is None  # veri yok → None, score 0 kabul edilir
    # liste girdisi de aynı biçimde işlenir
    assert R.derive_profiles([rec]) == p


def test_profile_roundtrip_and_score(monkeypatch, tmp_path):
    pf = tmp_path / "profiles.json"
    monkeypatch.setattr(R, "PROFILE_FILE", pf)
    p = R.derive_profiles({"model": "m2", "tool_stats": {
        "write_file": {"ok": 10, "total": 10}}})
    R.save_profiles(p)
    assert R.load_profiles() == p
    assert R.RoutingTable.profile_score("m2", "code") == 1.0
    assert R.RoutingTable.profile_score("m2", "deep") == 0.0

    s_with = R.ROUTING.score_model("m2", "code")
    monkeypatch.setattr(R, "load_profiles", lambda: {})
    s_without = R.ROUTING.score_model("m2", "code")
    assert round(s_with - s_without, 6) == 2.0


def test_refresh_profiles_from_records(monkeypatch, tmp_path):
    pf = tmp_path / "profiles.json"
    monkeypatch.setattr(R, "PROFILE_FILE", pf)
    rec = {"model": "m3", "tool_stats": {
        "debug_issue": {"ok": 3, "total": 4}}}
    out = R.refresh_profiles([rec])
    assert out["m3"]["deep"] == 0.75
    assert R.load_profiles()["m3"]["deep"] == 0.75


def test_route_falls_back_to_best_candidate(monkeypatch):
    # sabit tercih yoksa adaylar skora göre sıralanır
    monkeypatch.setattr(R.ROUTING, "_load", lambda: {})
    monkeypatch.setattr(R.ROUTING, "score_model",
                        lambda m, c, p="", burst=0.0: 5.0 if m == "best" else 1.0)
    assert R.ROUTING.route("code", ["a", "best", "c"]) == "best"
    assert R.ROUTING.route("code", []) is None
