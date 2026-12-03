"""OAuth hesap bağlama testleri — app kimlikleri, akış durumları,
sağlayıcı kayıt defteri (ağ çağrıları stub'lanır)."""

from __future__ import annotations

import pytest

from marjio.core import oauth


@pytest.fixture
def oauth_files(tmp_path, monkeypatch):
    """oauth_apps.json + oauth_pending.json'u tmp'ye yönlendir."""
    monkeypatch.setattr(oauth, "APPS_FILE", tmp_path / "oauth_apps.json")
    monkeypatch.setattr(oauth, "PENDING_FILE",
                        tmp_path / "oauth_pending.json")
    # Pakete gömülü gerçek app kimlikleri testleri etkilemesin —
    # varsayılan dosya boş bir yola yönlendirilir; testler kendi
    # _DEFAULTS_FILE'ını ayrıca patch'leyebilir.
    monkeypatch.setattr(oauth, "_DEFAULTS_FILE",
                        tmp_path / "oauth_apps.default.json")
    return tmp_path


class FakeStore:
    """ConnectionStore/CredentialStore ikamesi — save/remove kaydı."""

    def __init__(self):
        self.saved: dict[str, dict] = {}
        self.removed: list[str] = []

    def save(self, name, **fields):
        self.saved.setdefault(name, {}).update(
            {k: v for k, v in fields.items() if v is not None})
        return dict(self.saved[name])

    def remove(self, name):
        self.removed.append(name)
        return self.saved.pop(name, None) is not None

    def get(self, name):
        return self.saved.get(name)


@pytest.fixture
def fake_stores(monkeypatch):
    stores = {"connections": FakeStore(), "social": FakeStore()}

    class Conn(FakeStore):
        def __init__(self, *a, **k):
            super().__init__()
            self.saved = stores["connections"].saved
            self.removed = stores["connections"].removed

    class Soc(FakeStore):
        def __init__(self, *a, **k):
            super().__init__()
            self.saved = stores["social"].saved
            self.removed = stores["social"].removed

    monkeypatch.setattr("marjio.core.connections.ConnectionStore", Conn)
    monkeypatch.setattr("marjio.core.social.credentials.CredentialStore",
                        Soc)
    # public_view de lazım (connected/providers_public)
    for cls, key in ((Conn, "connections"), (Soc, "social")):
        def _pv(self, _s=stores[key]):
            return {k: {kk: vv for kk, vv in v.items()
                        if not kk.lower().endswith(
                            ("token", "secret", "key", "password"))}
                    for k, v in _s.saved.items()}
        cls.public_view = _pv
    return stores


class TestProviderRegistry:
    def test_all_providers_shape(self):
        assert set(oauth.PROVIDERS) == {
            "google", "github", "x", "facebook", "instagram", "tiktok"}
        for pid, spec in oauth.PROVIDERS.items():
            assert spec["name"] and spec["flow"] in ("code", "device")
            assert spec["scopes"] and spec["scope_tr"]
            assert spec["guide"]

    def test_store_map_targets_exist(self):
        from marjio.core.connections import SERVICES
        from marjio.core.social.credentials import PLATFORMS
        for pid, targets in oauth.STORE_MAP.items():
            assert pid in oauth.PROVIDERS
            for kind, name in targets:
                if kind == "connections":
                    assert name in SERVICES, (pid, name)
                else:
                    assert name in PLATFORMS, (pid, name)


class TestBundledDefaults:
    """oauth_apps.default.json — fixture dışında gerçek dosya.

    Dosya gitignore'lu (gerçek OAuth secret'ları içerebilir); ürüne
    gomulmeden once repo'da bulunmaz — o durumda test atlanır.
    """

    def test_google_bundled_ready(self, monkeypatch, tmp_path):
        import pytest
        from pathlib import Path
        defaults = (Path(oauth.__file__).with_name(
            "oauth_apps.default.json"))
        if not defaults.exists():
            pytest.skip("oauth_apps.default.json repoda yok "
                        "(gitignore'lu, secret icerir)")
        monkeypatch.setattr(oauth, "APPS_FILE",
                            tmp_path / "oauth_apps.json")
        creds = oauth.app_creds("google")
        assert creds.get("client_id", "").endswith(
            "apps.googleusercontent.com")
        assert oauth.app_ready("google")


class TestAppCreds:
    def test_save_read_remove(self, oauth_files):
        assert not oauth.app_ready("google")
        r = oauth.save_app_creds("google", "cid-1", "sec-1")
        assert r["client_id"] == "cid-1" and r["has_secret"]
        creds = oauth.app_creds("google")
        assert creds["client_id"] == "cid-1"
        assert creds["client_secret"] == "sec-1"  # çözülmüş gelir
        assert oauth.app_ready("google")
        assert oauth.remove_app_creds("google")
        assert not oauth.app_ready("google")

    def test_defaults_file_fallback_and_merge(self, oauth_files,
                                              tmp_path, monkeypatch):
        """Pakete gömülü varsayılan app kimlikleri: kullanıcı dosyası
        yoksa devreye girer; kullanıcı alan bazında ezer."""
        dfile = tmp_path / "oauth_apps.default.json"
        dfile.write_text(
            '{"google": {"client_id": "def-cid", "client_secret": "def-sec"},'
            ' "github": {"client_id": "gh-def"}}', encoding="utf-8")
        monkeypatch.setattr(oauth, "_DEFAULTS_FILE", dfile)
        # kullanıcı dosyası yok → varsayılan
        assert oauth.app_creds("google")["client_id"] == "def-cid"
        assert oauth.app_ready("google")
        # kullanıcı dosyası doğrudan yazılır (save_app_creds
        # client_id zorunlu — kısmi override dosya seviyesinde test)
        import json as _json
        oauth.APPS_FILE.write_text(_json.dumps(
            {"google": {"client_secret": "user-sec"}}), encoding="utf-8")
        creds = oauth.app_creds("google")
        assert creds["client_id"] == "def-cid"
        assert creds["client_secret"] == "user-sec"
        # github varsayılanı da hazır
        assert oauth.app_creds("github")["client_id"] == "gh-def"


class TestGhCliShortcut:
    def test_begin_device_uses_gh_cli_when_authed(self, oauth_files,
                                                  fake_stores, monkeypatch):
        """gh CLI girişliyse app kaydı olmadan anında bağlanır."""
        monkeypatch.setattr(oauth, "_gh_cli_account", lambda: {
            "access_token": "gho_cli", "scope": "repo read:user",
            "expires_in": 0,
            "_info": {"login": "DenizCodesTr", "id": 7}})
        r = oauth.begin_device("github")
        assert r["status"] == "connected"
        assert r["account"] == "DenizCodesTr"
        gh = fake_stores["connections"].saved.get("github") or {}
        assert gh.get("token") == "gho_cli"
        assert gh.get("username") == "DenizCodesTr"

    def test_begin_device_falls_back_to_device_flow(self, oauth_files,
                                                    monkeypatch):
        """gh yoksa klasik device akışı — app creds'siz hata verir."""
        monkeypatch.setattr(oauth, "_gh_cli_account", lambda: None)
        with pytest.raises(ValueError, match="app kimliği"):
            oauth.begin_device("github")
        # creds varsa device_code endpoint'ine gider (ağ çağrısını
        # stub'layıp device payload'ı doğrula)
        oauth.save_app_creds("github", "gh-cid")
        monkeypatch.setattr(oauth, "_token_request",
                            lambda url, fields: (_ for _ in ()).throw(
                                AssertionError("device flow _token_request "
                                               "kullanmaz")))
        import urllib.request

        class _R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self):
                return __import__("json").dumps({
                    "device_code": "dc", "user_code": "ABCD-1234",
                    "verification_uri":
                        "https://github.com/login/device",
                    "interval": 5, "expires_in": 900}).encode()
        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _R())
        r = oauth.begin_device("github")
        assert r["user_code"] == "ABCD-1234"
        assert r["state"]

    def test_client_id_required(self, oauth_files):
        with pytest.raises(ValueError):
            oauth.save_app_creds("google", "  ")
        with pytest.raises(ValueError):
            oauth.save_app_creds("myspace", "x")


class TestBeginFlow:
    def test_requires_app_creds(self, oauth_files):
        with pytest.raises(ValueError, match="app kimliği"):
            oauth.begin_flow("google", "http://127.0.0.1:8765/cb")

    def test_auth_url_and_pending(self, oauth_files):
        oauth.save_app_creds("google", "cid-9", "sec-9")
        r = oauth.begin_flow("google", "http://127.0.0.1:8765/api/oauth/callback")
        assert r["provider"] == "google" and r["state"]
        url = r["auth_url"]
        assert url.startswith("https://accounts.google.com/")
        assert "client_id=cid-9" in url
        assert "code_challenge=" in url
        assert "code_challenge_method=S256" in url
        assert "access_type=offline" in url
        pend = oauth._pending_read()
        assert r["state"] in pend
        assert pend[r["state"]]["provider"] == "google"

    def test_device_flow_rejects_code_provider(self, oauth_files):
        oauth.save_app_creds("google", "c", "s")
        with pytest.raises(ValueError):
            oauth.begin_device("google")


class TestDeviceFlow:
    def test_poll_pending(self, oauth_files, monkeypatch):
        oauth.save_app_creds("github", "gh-cid")
        state = "st-1"
        oauth._pending_write({state: {
            "provider": "github", "device_code": "dev-1",
            "interval": 5, "created": __import__("time").time()}})
        monkeypatch.setattr(oauth, "_token_request",
                            lambda url, fields: {"error": "authorization_pending"})
        assert oauth.poll_device_flow(state)["status"] == "pending"
        # pending kaydı korunur
        assert state in oauth._pending_read()

    def test_poll_expired_token(self, oauth_files, monkeypatch):
        import io
        import json as _json
        import urllib.error

        oauth.save_app_creds("github", "gh-cid")
        state = "st-2"
        oauth._pending_write({state: {
            "provider": "github", "device_code": "dev-1",
            "interval": 5, "created": __import__("time").time()}})

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_token(url, fields):
            raise urllib.error.HTTPError(
                url, 400, "err", {}, _Resp(_json.dumps(
                    {"error": "expired_token"}).encode()))

        monkeypatch.setattr(oauth, "_token_request", fake_token)
        assert oauth.poll_device_flow(state)["status"] == "expired"
        assert state not in oauth._pending_read()

    def test_poll_connected_stores_github(self, oauth_files, fake_stores,
                                          monkeypatch):
        oauth.save_app_creds("github", "gh-cid")
        state = "st-3"
        oauth._pending_write({state: {
            "provider": "github", "device_code": "dev-1",
            "interval": 5, "created": __import__("time").time()}})
        monkeypatch.setattr(oauth, "_token_request",
                            lambda url, fields: {"access_token": "gho_1",
                                                 "scope": "repo read:user"})
        monkeypatch.setattr(oauth, "_userinfo",
                            lambda url, tok: {"login": "deniz",
                                              "id": 42})
        r = oauth.poll_device_flow(state)
        assert r["status"] == "connected"
        assert r["account"] == "deniz"
        gh = fake_stores["connections"].saved.get("github") or {}
        assert gh.get("token") == "gho_1"
        assert gh.get("username") == "deniz"


class TestCompleteCodeFlow:
    def test_happy_path_google(self, oauth_files, fake_stores, monkeypatch):
        oauth.save_app_creds("google", "gcid", "gsec")
        state = "st-g"
        oauth._pending_write({state: {
            "provider": "google", "verifier": "v",
            "redirect_uri": "http://127.0.0.1:8765/api/oauth/callback",
            "created": __import__("time").time()}})
        monkeypatch.setattr(oauth, "_token_request",
                            lambda url, fields: {
                                "access_token": "g-at",
                                "refresh_token": "g-rt",
                                "expires_in": 3600,
                                "scope": "openid email"})
        monkeypatch.setattr(oauth, "_userinfo",
                            lambda url, tok: {"email": "a@gmail.com",
                                              "name": "Ali"})
        r = oauth.complete_code_flow(state, "code-1")
        assert r["ok"] and r["account"] == "Ali"
        conn = fake_stores["connections"].saved.get("google") or {}
        assert conn.get("access_token") == "g-at"
        assert conn.get("refresh_token") == "g-rt"
        assert conn.get("email") == "a@gmail.com"
        yt = fake_stores["social"].saved.get("youtube") or {}
        assert yt.get("refresh_token") == "g-rt"
        assert yt.get("client_id") == "gcid"
        assert state not in oauth._pending_read()

    def test_bad_state_rejected(self, oauth_files):
        with pytest.raises(ValueError, match="state"):
            oauth.complete_code_flow("yok-boyle", "c")


class TestDisconnectAndPublic:
    def test_disconnect_removes_all_targets(self, oauth_files, fake_stores,
                                            monkeypatch):
        oauth.save_app_creds("google", "gcid", "gsec")
        state = "st-d"
        oauth._pending_write({state: {
            "provider": "google", "verifier": "v",
            "redirect_uri": "http://x/cb",
            "created": __import__("time").time()}})
        monkeypatch.setattr(oauth, "_token_request",
                            lambda url, fields: {"access_token": "at",
                                                 "refresh_token": "rt"})
        monkeypatch.setattr(oauth, "_userinfo", lambda url, tok: {})
        oauth.complete_code_flow(state, "c")
        assert oauth.disconnect("google")
        assert "google" in fake_stores["connections"].removed
        assert "youtube" in fake_stores["social"].removed

    def test_providers_public_shape(self, oauth_files):
        oauth.save_app_creds("github", "gh-cid")
        ps = {p["id"]: p for p in oauth.providers_public()}
        assert ps["github"]["app_ready"] is True
        assert ps["google"]["app_ready"] is False
        for p in ps.values():
            assert "access_token" not in str(p.get("connected"))
