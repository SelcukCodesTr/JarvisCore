"""Ayarlar sistemi testleri — şema doğrulama + endpoint'ler."""
import pytest
from fastapi.testclient import TestClient

import marjio.server.app as srv
from marjio.server.app import app
from marjio.core.settings import SettingsStore


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("marjio.server.app.DATA", tmp_path)
    from marjio.core.journal import Journal
    from marjio.core.memory import MemoryStore
    from marjio.core.models import ModelInventory
    from marjio.core.workspace import WorkspaceRegistry
    monkeypatch.setattr(srv, "journal",
                        Journal(tmp_path / "journal.jsonl"))
    monkeypatch.setattr(srv, "memory",
                        MemoryStore(tmp_path / "memory.json"))
    monkeypatch.setattr(srv, "workspaces",
                        WorkspaceRegistry(tmp_path / "workspaces.json"))
    monkeypatch.setattr(srv, "models",
                        ModelInventory(tmp_path / "models.json"))
    monkeypatch.setattr(srv, "settings",
                        SettingsStore(tmp_path / "settings.json"))
    srv.media.defaults = {}
    srv.media.vram_min_mb = 9 * 1024
    return TestClient(app)


class TestSettingsStore:
    def test_defaults_present(self, tmp_path):
        from marjio.core.settings import SettingsStore
        s = SettingsStore(tmp_path / "s.json")
        vals = s.all()
        assert vals["models"]["idle_unload_seconds"] == 600
        assert vals["media"]["video_steps"] == 30
        assert vals["ui"]["theme"] == "dark"

    def test_update_and_persist(self, tmp_path):
        from marjio.core.settings import SettingsStore
        s = SettingsStore(tmp_path / "s.json")
        res = s.update("media", {"video_steps": 20})
        assert res["ok"] and res["applied"]["video_steps"] == 20
        s2 = SettingsStore(tmp_path / "s.json")
        assert s2.get("media", "video_steps") == 20

    def test_invalid_rejected(self, tmp_path):
        from marjio.core.settings import SettingsStore
        s = SettingsStore(tmp_path / "s.json")
        res = s.update("media", {"video_steps": 5})
        assert res["ok"] is False
        assert "video_steps" in res["errors"]
        assert s.get("media", "video_steps") == 30  # değişmedi

    def test_unknown_group_and_key(self, tmp_path):
        from marjio.core.settings import SettingsStore
        s = SettingsStore(tmp_path / "s.json")
        assert s.update("yok", {"a": 1})["ok"] is False
        res = s.update("media", {"olmayan": 1})
        assert res["errors"]["olmayan"] == "Bilinmeyen ayar"

    def test_stored_only_explicit(self, tmp_path):
        from marjio.core.settings import SettingsStore
        s = SettingsStore(tmp_path / "s.json")
        s.update("policy", {"require_approval_write": False})
        st = s.stored("policy")
        assert st == {"require_approval_write": False}
        assert "require_approval_run_command" not in st

    def test_get_returns_deepcopy(self, tmp_path):
        """A1: liste/dict ayarlarında canlı referans sızmamalı."""
        s = SettingsStore(tmp_path / "s.json")
        s.update("takvim", {"custom_days": [{"ad": "Yildonumu",
                                              "tarih": "11-23"}]})
        got = s.get("takvim", "custom_days")
        got[0]["ad"] = "Bozuldu"
        got.append({"ad": "Ek", "tarih": "01-01"})
        assert s.get("takvim", "custom_days") == [
            {"ad": "Yildonumu", "tarih": "11-23"}]

    def test_all_and_stored_return_deepcopies(self, tmp_path):
        s = SettingsStore(tmp_path / "s.json")
        s.update("ekip", {"roles": [{"ad": "Analist", "yonerge": "x"}]})
        allv = s.all()
        allv["ekip"]["roles"][0]["ad"] = "Bozuldu"
        st = s.stored("ekip")
        st["roles"].append({"ad": "Ek"})
        assert s.get("ekip", "roles") == [
            {"ad": "Analist", "yonerge": "x"}]

    def test_schema_returns_deepcopy(self, tmp_path):
        s = SettingsStore(tmp_path / "s.json")
        sch = s.schema()
        spec = next(x for x in sch["ui"] if x["key"] == "theme")
        spec["options"].append("bozuk")
        spec["default"] = "bozuk"
        fresh = s.schema()
        fresh_spec = next(x for x in fresh["ui"] if x["key"] == "theme")
        # Q3: tema artık 5 preset içeriyor (değişiklik şemaya yansır)
        assert fresh_spec["options"][:2] == ["dark", "light"]
        assert "morlak" in fresh_spec["options"]
        assert "bozuk" not in fresh_spec["options"]
        assert fresh_spec["default"] == "dark"

    def test_update_does_not_alias_input_or_applied(self, tmp_path):
        s = SettingsStore(tmp_path / "s.json")
        raw = [{"ad": "Analist", "yonerge": "x"}]
        res = s.update("ekip", {"roles": raw})
        raw[0]["ad"] = "Disaridan bozuldu"
        res["applied"]["roles"][0]["ad"] = "Applied bozuldu"
        assert s.get("ekip", "roles") == [
            {"ad": "Analist", "yonerge": "x"}]


class TestSettingsEndpoints:
    def test_get_settings(self, client):
        r = client.get("/api/settings")
        assert r.status_code == 200
        body = r.json()
        assert "values" in body and "schema" in body
        assert "models" in body["values"]

    def test_put_settings(self, client):
        r = client.put("/api/settings/ui",
                       json={"font_scale": 1.1})
        assert r.status_code == 200
        assert r.json()["applied"]["font_scale"] == 1.1

    def test_put_invalid(self, client):
        r = client.put("/api/settings/media", json={"video_steps": 999})
        # 999 > max 100 → hata ama applied boş → 400
        assert r.status_code in (400, 200)
        if r.status_code == 200:
            assert r.json()["errors"]

    def test_put_unknown_group(self, client):
        r = client.put("/api/settings/hayir", json={"x": 1})
        assert r.status_code == 400

    def test_fs_list(self, client):
        r = client.get("/api/fs/list", params={"path": "."})
        assert r.status_code == 200
        assert r.json()["ok"] is True

    def test_list_preserves_dict_items(self, tmp_path):
        """custom_days / kosullar.rules / ekip.roles gibi nesne
        öğeli listeler JSON yapılarını korumalı (str'e çevrilmemeli)."""
        from marjio.core.settings import SettingsStore
        s = SettingsStore(tmp_path / "s.json")
        res = s.update("takvim", {"custom_days":
                                  [{"ad": "Yıldönümü", "tarih": "12-25"}]})
        assert res["ok"]
        assert s.get("takvim", "custom_days") == \
            [{"ad": "Yıldönümü", "tarih": "12-25"}]
        res2 = s.update("kosullar", {"rules":
                                     [{"metrik": "gpu_util", "op": ">",
                                       "deger": 90, "mesaj": "aşırı"}]})
        assert res2["ok"]
        assert s.get("kosullar", "rules")[0]["deger"] == 90

    def test_backup_roundtrip(self, client):
        r = client.post("/api/backup")
        assert r.status_code == 200
        name = r.json()["file"]
        lst = client.get("/api/backups").json()["backups"]
        assert any(b["name"] == name for b in lst)
        dl = client.get(f"/api/backups/{name}/download")
        assert dl.status_code == 200
        # restore mevcut veriye dokunmadan ayrı klasöre açar
        rs = client.post(f"/api/backups/{name}/restore")
        assert rs.status_code == 200
        assert "_restore_" in rs.json()["restored_to"]
        # path traversal reddedilir
        bad = client.post("/api/backups/..%2F..%2Fevil.zip/restore")
        assert bad.status_code in (400, 404)

    def test_critical_dirs_setting(self, client):
        r = client.put("/api/settings/policy",
                       json={"critical_dirs": ["E:\\KritikDeneme"]})
        assert r.status_code == 200
        from marjio.policy.locations import classify_location
        from marjio.policy.model import LocationClass
        assert classify_location(r"E:\KritikDeneme\x.txt")[0] \
            == LocationClass.PROTECTED
        # temizlik — diğer testleri etkilemesin
        from marjio.policy import locations
        locations.set_extra_protected([])


class TestLevelGates:
    """Seviye kilitli kişiselleştirme ayarları (character.FEATURE_UNLOCKS)."""

    def _seed_xp(self, tmp_path, monkeypatch, xp):
        from marjio.core import character as ch
        monkeypatch.setattr(ch, "_FILE", tmp_path / "character.json")
        if xp:
            ch.award("seed", xp)

    def test_theme_locked_for_toz(self, client, tmp_path, monkeypatch):
        self._seed_xp(tmp_path, monkeypatch, 0)
        r = client.put("/api/settings/ui", json={"theme": "light"})
        assert r.status_code == 403
        assert "Çırak" in str(r.json())

    def test_theme_default_allowed_for_toz(self, client, tmp_path,
                                           monkeypatch):
        self._seed_xp(tmp_path, monkeypatch, 0)
        r = client.put("/api/settings/ui", json={"theme": "dark"})
        assert r.status_code == 200

    def test_ungated_key_still_works(self, client, tmp_path, monkeypatch):
        self._seed_xp(tmp_path, monkeypatch, 0)
        r = client.put("/api/settings/ui", json={"font_scale": 1.25})
        assert r.status_code == 200
        assert r.json()["applied"]["font_scale"] == 1.25

    def test_mixed_body_filters_locked(self, client, tmp_path, monkeypatch):
        self._seed_xp(tmp_path, monkeypatch, 0)
        r = client.put("/api/settings/ui",
                       json={"theme": "light", "font_scale": 1.25})
        assert r.status_code == 200
        body = r.json()
        assert body["applied"]["font_scale"] == 1.25
        assert "theme" not in body["applied"]
        assert "theme" in body["locked"]

    def test_unlocked_at_cirak(self, client, tmp_path, monkeypatch):
        self._seed_xp(tmp_path, monkeypatch, 60)   # Çırak eşiği
        r = client.put("/api/settings/ui", json={"theme": "morlak"})
        assert r.status_code == 200
        assert r.json()["applied"]["theme"] == "morlak"
        # ama vurgu rengi hâlâ Usta kilitli
        r2 = client.put("/api/settings/ui",
                        json={"accent_color": "#ff0000"})
        assert r2.status_code == 403


class TestArayuzKisisellik:
    """Arayüz & Kişilik katmanı — erişilebilirlik paketi ayarları."""

    def test_new_ui_keys_defaults(self, tmp_path):
        s = SettingsStore(tmp_path / "s.json")
        vals = s.all()["ui"]
        assert vals["accessibility_preset"] == "kapalı"
        assert vals["auto_theme"] == "kapalı"
        assert vals["font_scale"] == 1.0

    def test_font_scale_continuous(self, tmp_path):
        s = SettingsStore(tmp_path / "s.json")
        res = s.update("ui", {"font_scale": 1.07})
        assert res["ok"] and res["applied"]["font_scale"] == 1.07

    def test_font_scale_bounds(self, tmp_path):
        s = SettingsStore(tmp_path / "s.json")
        assert s.update("ui", {"font_scale": 1.5})["ok"] is False
        assert s.update("ui", {"font_scale": 0.5})["ok"] is False

    def test_preset_and_auto_theme_options(self, tmp_path):
        s = SettingsStore(tmp_path / "s.json")
        assert s.update("ui", {"accessibility_preset": "büyük yazı"})["ok"]
        assert s.update("ui", {"accessibility_preset": "yok"})["ok"] is False
        assert s.update("ui", {"auto_theme": "light"})["ok"]
        assert s.update("ui", {"auto_theme": "mor"})["ok"] is False


class TestZekaUretim:
    """Zeka & Üretim katmanı — medya eşiği + TTS sesi düzeltmeleri."""

    def test_image_vram_default_and_update(self, tmp_path):
        s = SettingsStore(tmp_path / "s.json")
        assert s.get("media", "image_vram_min_mb") == 6144
        res = s.update("media", {"image_vram_min_mb": 8192})
        assert res["ok"] and res["applied"]["image_vram_min_mb"] == 8192
        assert s.update("media", {"image_vram_min_mb": 99999})["ok"] is False

    def test_tts_voice_free_value(self, tmp_path):
        """tts_voice optionsuz — ikinci piper ses kurulduğunda
        PUT'un options'a takılmaması gerekir (regresyon)."""
        s = SettingsStore(tmp_path / "s.json")
        res = s.update("media", {"tts_voice": "tr_TR-piper-low"})
        assert res["ok"] and res["applied"]["tts_voice"] == \
            "tr_TR-piper-low"

    def test_apply_settings_wires_image_vram(self, monkeypatch):
        import marjio.server.app as srv
        fake = {"media": {"image_vram_min_mb": 8192,
                          "vram_min_mb": 9216,
                          "ram_min_mb": 12288}}
        monkeypatch.setattr(srv.settings, "all", lambda: fake)
        srv._apply_settings("media", {})
        assert srv.media.image_vram_min_mb == 8192

    def test_autoload_guard_under_pytest(self):
        """startup_autoload pytest'te süreç başlatmaz — guard
        davranışı belgelenir (model spawn yalnızca gerçek açılışta)."""
        import marjio.server.modelops as mo
        mo._AUTOLOAD_DONE = False
        assert mo.startup_autoload(background=False) is False
