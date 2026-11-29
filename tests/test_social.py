"""Sosyal medya altyapısı testleri — credential store, politika,
servis limitleri, adaptör akışları (HTTP mock'lu)."""

from __future__ import annotations

import pytest

from marjio.core.social.base import PostContent, PostResult
from marjio.core.social.credentials import CredentialStore
from marjio.core.social.service import SocialService
from marjio.policy.engine import PolicyEngine
from marjio.policy.model import (Action, ActionType, PermissionMode)


# ---------- CredentialStore -------------------------------------------------

class TestCredentials:
    def test_roundtrip(self, tmp_path):
        cs = CredentialStore(tmp_path)
        cs.save("instagram", ig_user_id="123", access_token="tok")
        acc = cs.get("instagram")
        assert acc["ig_user_id"] == "123"
        assert acc["access_token"] == "tok"
        assert cs.configured("instagram")

    def test_public_view_hides_tokens(self, tmp_path):
        cs = CredentialStore(tmp_path)
        cs.save("youtube", refresh_token="r", client_id="c",
                client_secret="s", channel="test")
        pub = cs.public_view()["youtube"]
        assert "refresh_token" not in pub
        assert "client_secret" not in pub
        assert pub["channel"] == "test"

    def test_unconfigured_platform(self, tmp_path):
        cs = CredentialStore(tmp_path)
        cs.save("tiktok", access_token="t")  # open_id eksik
        assert not cs.configured("tiktok")
        assert cs.configured("instagram") is False

    def test_remove(self, tmp_path):
        cs = CredentialStore(tmp_path)
        cs.save("instagram", ig_user_id="1", access_token="t")
        assert cs.remove("instagram")
        assert cs.get("instagram") is None


# ---------- PolicyEngine ----------------------------------------------------

class TestSocialPolicy:
    def _engine(self, mode):
        e = PolicyEngine()
        e.set_mode(mode)
        return e

    def test_yasak_mode_denies(self):
        e = self._engine(PermissionMode.YASAK)
        d = e.evaluate(Action(type=ActionType.SOCIAL_POST,
                               detail="instagram post"))
        assert not d.allowed
        assert "yasak" in d.reason or d.matched_rule.startswith("mode-deny")

    def test_serbest_requires_approval_by_default(self):
        e = self._engine(PermissionMode.SERBEST)
        d = e.evaluate(Action(type=ActionType.SOCIAL_POST,
                               detail="instagram post"))
        assert not d.allowed and d.requires_approval

    def test_user_override_allows_autonomy(self):
        e = self._engine(PermissionMode.SERBEST)
        e.set_approval_overrides({ActionType.SOCIAL_POST: False})
        d = e.evaluate(Action(type=ActionType.SOCIAL_POST,
                               detail="instagram post"))
        assert d.allowed and not d.requires_approval

    def test_high_risk(self):
        e = self._engine(PermissionMode.SERBEST)
        d = e.evaluate(Action(type=ActionType.SOCIAL_POST,
                               detail="post"))
        from marjio.policy.model import RiskLevel
        assert d.risk == RiskLevel.HIGH


# ---------- SocialService ----------------------------------------------------

class _FakeAdapter:
    """Test adaptörü — gerçek API çağırmaz."""

    def __init__(self, store, ok=True):
        self.store = store
        self.ok = ok
        self.calls = []
        self.platform = "fake"

    def configured(self):
        return True

    def post(self, content):
        self.calls.append(content)
        return PostResult(self.ok, "fake",
                          post_id="pid1" if self.ok else "",
                          url="https://x/p/1" if self.ok else "",
                          error="" if self.ok else "api hatası")

    def status(self):
        return {"platform": "fake", "configured": True}

    def account(self):
        return {}

    def limits(self):
        return {}


class TestService:
    @pytest.fixture
    def svc(self, tmp_path):
        s = SocialService(directory=tmp_path)
        fake = _FakeAdapter(s.store)
        s.adapters["fake"] = fake
        return s, fake

    def test_success_counts_and_journals(self, svc):
        s, fake = svc
        logs = []
        s.journal = lambda *a, **k: logs.append((a, k))
        r = s.post("fake", PostContent(text="merhaba"))
        assert r.ok
        assert s._today_count("fake") == 1
        assert logs and logs[0][0][0] == "social"

    def test_daily_limit(self, svc, monkeypatch):
        s, fake = svc
        monkeypatch.setattr(s, "_limits", lambda: {"fake": 2})
        for _ in range(2):
            assert s.post("fake", PostContent(text=f"t{_}")).ok
        r = s.post("fake", PostContent(text="t3"))
        assert not r.ok and "limit" in r.error.lower()

    def test_dedupe_same_day(self, svc):
        s, fake = svc
        c = PostContent(text="aynı", media_urls=["https://x/1.jpg"])
        assert s.post("fake", c).ok
        r = s.post("fake", c)
        assert not r.ok and "zaten" in r.error

    def test_unconfigured(self, tmp_path):
        s = SocialService(directory=tmp_path)
        r = s.post("instagram", PostContent(text="x"))
        assert not r.ok and "bağlı değil" in r.error

    def test_unknown_platform(self, tmp_path):
        s = SocialService(directory=tmp_path)
        r = s.post("myspace", PostContent())
        assert not r.ok and "Bilinmeyen" in r.error


# ---------- DPAPI + alan temizleme + token yaşı + limitler -------------------

class TestCredentialHardening:
    def test_secret_encrypted_at_rest(self, tmp_path):
        cs = CredentialStore(tmp_path)
        cs.save("instagram", ig_user_id="1", access_token="s3cr3t-tok")
        raw = (tmp_path / "accounts.json").read_text(encoding="utf-8")
        assert "s3cr3t-tok" not in raw          # diskte şifreli/önekli
        # ama API'den okunduğunda çözülmüş gelir
        assert cs.get("instagram")["access_token"] == "s3cr3t-tok"
        assert "access_token" not in cs.public_view()["instagram"]

    def test_plaintext_legacy_still_reads(self, tmp_path):
        import json
        (tmp_path / "accounts.json").write_text(json.dumps(
            {"instagram": {"ig_user_id": "9", "access_token": "eski"}}),
            encoding="utf-8")
        cs = CredentialStore(tmp_path)
        assert cs.get("instagram")["access_token"] == "eski"

    def test_empty_string_clears_field(self, tmp_path):
        cs = CredentialStore(tmp_path)
        cs.save("instagram", ig_user_id="1", access_token="t",
                profile_url="https://x.test")
        cs.save("instagram", profile_url="")
        acc = cs.get("instagram")
        assert "profile_url" not in acc          # temizlendi
        assert acc["access_token"] == "t"        # sır korundu
        assert cs.configured("instagram")


class TestStatusExtras:
    def test_limits_defaults_and_last_posts(self, tmp_path):
        s = SocialService(directory=tmp_path)
        st = s.status()
        assert st["limits"]["instagram"] == 25
        assert st["limits"]["youtube"] == 10
        assert st["char_limits"]["instagram"]["text"] == 2200
        assert "token_age" in st and "last_posts" in st

    def test_limits_settings_override(self, tmp_path, monkeypatch):
        import marjio.server.app as srv

        class _St:
            def get(self, grp, key, default=None):
                return {"social_daily_instagram": 7}.get(key, default)

        monkeypatch.setattr(srv, "settings", _St())
        s = SocialService(directory=tmp_path)
        assert s._limits()["instagram"] == 7
        assert s._limits()["youtube"] == 10      # ayar yoksa varsayılan

    def test_token_age_warns_when_stale(self, tmp_path):
        import json
        import time
        s = SocialService(directory=tmp_path)
        s.store.save("tiktok", access_token="t", open_id="o")
        f = tmp_path / "accounts.json"
        d = json.loads(f.read_text(encoding="utf-8"))
        d["tiktok"]["updated_at"] = time.time() - 3 * 86400
        f.write_text(json.dumps(d), encoding="utf-8")
        ta = s.status()["token_age"]["tiktok"]
        assert ta["ttl_days"] == 1
        assert "dolmu" in ta["warn"] or "geçerli" in ta["warn"]

    def test_last_post_recorded_on_failure(self, tmp_path):
        s = SocialService(directory=tmp_path)
        fake = _FakeAdapter(s.store, ok=False)
        s.adapters["fake"] = fake
        s.post("fake", PostContent(text="x"))
        lp = s.status()["last_posts"]["fake"]
        assert lp["ok"] is False and "api hatası" in lp["error"]


# ---------- Instagram adaptörü (HTTP mock) -----------------------------------

class TestInstagramAdapter:
    def _adapter(self, tmp_path):
        from marjio.core.social.instagram import InstagramAdapter
        cs = CredentialStore(tmp_path)
        cs.save("instagram", ig_user_id="42", access_token="tok")
        return InstagramAdapter(cs)

    def test_unconfigured(self, tmp_path):
        from marjio.core.social.instagram import InstagramAdapter
        ad = InstagramAdapter(CredentialStore(tmp_path))
        r = ad.post(PostContent(text="x", media_urls=["https://x/1.jpg"]))
        assert not r.ok and "bağlı değil" in r.error

    def test_no_media_rejected(self, tmp_path):
        ad = self._adapter(tmp_path)
        r = ad.post(PostContent(text="sadece metin"))
        assert not r.ok and "görsel/video" in r.error

    def test_single_image_flow(self, tmp_path, monkeypatch):
        ad = self._adapter(tmp_path)
        calls = []

        def fake_json(url, **kw):
            calls.append((url, kw))
            if url.endswith("/media") and kw.get("method") == "POST":
                return {"id": "cid1"}
            if url.endswith("/media_publish"):
                return {"id": "mid1"}
            if "/mid1" in url:
                return {"permalink": "https://instagram.com/p/abc"}
            return {}

        monkeypatch.setattr(ad, "_json", fake_json)
        r = ad.post(PostContent(
            text="test", media_urls=["https://x/pic.jpg"]))
        assert r.ok and r.post_id == "mid1"
        assert r.url == "https://instagram.com/p/abc"

    def test_api_error_propagates(self, tmp_path, monkeypatch):
        ad = self._adapter(tmp_path)
        monkeypatch.setattr(
            ad, "_json",
            lambda url, **kw: {"error": {"message": "bad token"}})
        r = ad.post(PostContent(
            text="t", media_urls=["https://x/pic.jpg"]))
        assert not r.ok and "bad token" in r.error

    def test_verify_unconfigured_and_ok(self, tmp_path, monkeypatch):
        ad = self._adapter(tmp_path)
        # yapılandırılmış ama /me hata dönerse
        monkeypatch.setattr(ad, "_json",
                            lambda url, **kw: {"error": {"message": "bad"}})
        ok, detail = ad.verify()
        assert not ok and "bad" in detail
        monkeypatch.setattr(ad, "_json",
                            lambda url, **kw: {"id": "1",
                                               "username": "kullanici"})
        ok, detail = ad.verify()
        assert ok and "kullanici" in detail


# ---------- TikTok adaptörü (refresh akışı) -----------------------------------

class TestTikTokRefresh:
    def _adapter(self, tmp_path):
        from marjio.core.social.tiktok import TikTokAdapter
        cs = CredentialStore(tmp_path)
        cs.save("tiktok", access_token="eski", open_id="oid",
                client_key="ck", client_secret="cs",
                refresh_token="rt-eski")
        return TikTokAdapter(cs)

    def test_refresh_saves_new_tokens(self, tmp_path, monkeypatch):
        ad = self._adapter(tmp_path)

        def fake_json(url, **kw):
            if "oauth/token" in url:
                return {"data": {"access_token": "yeni",
                                 "refresh_token": "rt-yeni",
                                 "expires_in": 86400}}
            return {"error": {"code": "access_token_invalid"}}

        monkeypatch.setattr(ad, "_json", fake_json)
        assert ad._refresh() is True
        acc = ad.account()
        assert acc["access_token"] == "yeni"
        assert acc["refresh_token"] == "rt-yeni"
        assert acc["token_expires_at"] > 0

    def test_call_retries_once_after_refresh(self, tmp_path, monkeypatch):
        ad = self._adapter(tmp_path)
        state = {"n": 0}

        def fake_json(url, **kw):
            if "oauth/token" in url:
                return {"data": {"access_token": "yeni",
                                 "refresh_token": "rt2"}}
            return {}

        monkeypatch.setattr(ad, "_json", fake_json)

        def flaky():
            state["n"] += 1
            # İlk çağrı eski token'la auth hatası, ikincisi başarılı
            if state["n"] == 1:
                return {"error": {"code": "access_token_invalid"}}
            return {"data": {"user": {"open_id": "oid"}}}

        resp = ad._call(flaky)
        assert state["n"] == 2
        assert resp["data"]["user"]["open_id"] == "oid"

    def test_refresh_without_creds_is_noop(self, tmp_path):
        from marjio.core.social.tiktok import TikTokAdapter
        cs = CredentialStore(tmp_path)
        cs.save("tiktok", access_token="t", open_id="o")
        ad = TikTokAdapter(cs)
        assert ad._refresh() is False


# ---------- Sohbet tool dispatch (_impl._social_post_intent) -----------------

class _FakeDecision:
    def __init__(self, allowed, requires_approval=False, reason=""):
        self.allowed = allowed
        self.requires_approval = requires_approval
        self.reason = reason
        self.risk = "yüksek"
        self.matched_rule = "always-approval:social_post"


class _FakeEngine:
    def __init__(self, decision):
        self._d = decision

    def evaluate(self, action):
        return self._d


class _FakeSocial:
    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []

    def post(self, platform, content, *, approved=False):
        self.calls.append((platform, content, approved))
        return PostResult(self.ok, platform,
                          post_id="pid" if self.ok else "",
                          url="https://x/post/1" if self.ok else "",
                          error="" if self.ok else "api hatası")


class TestSocialChatTool:
    @pytest.fixture
    def impl(self, monkeypatch):
        from marjio.server import app as srv
        from marjio.server.routes.chat import _impl
        monkeypatch.setattr(_impl, "_pending_tools", [])
        monkeypatch.setattr(_impl, "_pending_save", lambda: None)
        monkeypatch.setattr(srv, "_journal_decision", lambda *a, **k: None)
        return _impl, srv

    def test_alias_and_pending(self, impl, monkeypatch):
        i, srv = impl
        monkeypatch.setattr(i, "engine", _FakeEngine(
            _FakeDecision(False, requires_approval=True,
                          reason="onay gerekli")))
        out = i._social_post_intent(
            {"tool": "social_post", "platform": "insta",
             "text": "merhaba"})
        assert "onay" in out["reply"]
        pend = i._pending_tools[0]
        assert pend["kind"] == "social_post"
        assert pend["platform"] == "instagram"
        assert pend["content"]["text"] == "merhaba"

    def test_allowed_posts_directly(self, impl, monkeypatch):
        i, srv = impl
        monkeypatch.setattr(i, "engine", _FakeEngine(
            _FakeDecision(True)))
        fake = _FakeSocial(ok=True)
        monkeypatch.setattr(srv, "social", fake)
        out = i._social_post_intent(
            {"tool": "social_post", "platform": "youtube",
             "title": "Test", "text": "açıklama",
             "media_paths": ["C:/x/v.mp4"]})
        assert "Paylaşıldı" in out["reply"]
        plat, content, approved = fake.calls[0]
        assert plat == "youtube" and approved
        assert content.media_paths == ["C:/x/v.mp4"]
        assert content.kind == "video"

    def test_unknown_platform(self, impl, monkeypatch):
        i, srv = impl
        out = i._social_post_intent(
            {"tool": "social_post", "platform": "myspace", "text": "x"})
        assert "platform" in out["reply"].lower()

    def test_empty_content_rejected(self, impl, monkeypatch):
        i, srv = impl
        out = i._social_post_intent(
            {"tool": "social_post", "platform": "instagram"})
        assert "Ne paylaşayım" in out["reply"]

    def test_denied_by_policy(self, impl, monkeypatch):
        i, srv = impl
        monkeypatch.setattr(i, "engine", _FakeEngine(
            _FakeDecision(False, requires_approval=False,
                          reason="yasak mod")))
        out = i._social_post_intent(
            {"tool": "social_post", "platform": "tiktok", "text": "x"})
        assert "engellendi" in out["reply"]
        assert not i._pending_tools
