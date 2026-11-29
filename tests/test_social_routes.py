"""Sosyal medya HTTP endpoint regresyon testleri.

core/social/* birim testleri test_social.py'de; burada
routes/social/__init__.py'nin FastAPI yüzeyi sınanır:
hesap CRUD, post politika akışı (onay/ret), taslak yaşam döngüsü.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import marjio.server.app as srv  # noqa: F401 — bootstrap


class _FakeStore:
    def __init__(self):
        self.accounts = {}

    def public_view(self):
        return {p: {"configured": True} for p in self.accounts}

    def save(self, platform, **fields):
        self.accounts.setdefault(platform, {}).update(fields)
        return fields

    def configured(self, platform):
        return platform in self.accounts

    def remove(self, platform):
        return self.accounts.pop(platform, None) is not None


class _FakeSocial:
    def __init__(self):
        self.store = _FakeStore()
        self.posts = []

    def status(self):
        return {"ok": True}

    def verify(self, platform):
        return True, "doğrulandı"

    def post(self, platform, content, approved=False):
        self.posts.append((platform, content, approved))
        from marjio.core.social.base import PostResult
        return PostResult(ok=True, platform=platform,
                          post_id="p1", url="https://x.test/p1")


class _Decision:
    def __init__(self, allowed, requires_approval=False, reason="test"):
        self.allowed = allowed
        self.requires_approval = requires_approval
        self.reason = reason
        self.risk = type("R", (), {"value": "low"})()
        self.matched_rule = "test-rule"

    def to_dict(self):
        return {"allowed": self.allowed,
                "requires_approval": self.requires_approval,
                "reason": self.reason,
                "risk": self.risk.value,
                "rule": self.matched_rule}


class _FakeEngine:
    def __init__(self, decision):
        self._d = decision

    def evaluate(self, action):
        return self._d


@pytest.fixture
def soc(monkeypatch):
    fake = _FakeSocial()
    monkeypatch.setattr(srv, "social", fake)
    monkeypatch.setattr(srv, "_pending_save", lambda: None)
    monkeypatch.setattr(srv, "draft_store", None)
    monkeypatch.setattr(srv, "content_pipeline", None)
    srv._pending_tools.clear()
    return fake


@pytest.fixture
def client():
    return TestClient(srv.app)


class TestAccounts:
    def test_status_and_accounts(self, client, soc):
        assert client.get("/api/social/status").status_code == 200
        r = client.get("/api/social/accounts")
        assert r.status_code == 200 and r.json() == {}

    def test_save_unknown_platform(self, client, soc):
        r = client.post("/api/social/accounts/myspace",
                        json={"fields": {"x": "1"}})
        assert r.status_code == 400

    def test_save_empty_fields(self, client, soc):
        r = client.post("/api/social/accounts/instagram",
                        json={"fields": {}})
        assert r.status_code == 400

    def test_save_verify_remove(self, client, soc):
        r = client.post("/api/social/accounts/instagram",
                        json={"fields": {"ig_user_id": "1",
                                         "access_token": "t"}})
        assert r.status_code == 200 and r.json()["ok"]
        assert soc.store.configured("instagram")
        rv = client.post("/api/social/accounts/instagram/verify")
        assert rv.status_code == 200 and rv.json()["ok"]
        rd = client.delete("/api/social/accounts/instagram")
        assert rd.status_code == 200 and rd.json()["ok"]
        assert not soc.store.configured("instagram")


class TestPost:
    def test_unknown_platform_400(self, client, soc):
        r = client.post("/api/social/post",
                        json={"platform": "myspace", "text": "x"})
        assert r.status_code == 400

    def test_denied_403(self, client, soc, monkeypatch):
        monkeypatch.setattr(srv, "engine",
                            _FakeEngine(_Decision(False)))
        r = client.post("/api/social/post",
                        json={"platform": "instagram", "text": "x"})
        assert r.status_code == 403
        assert not soc.posts

    def test_requires_approval_goes_pending(self, client, soc,
                                            monkeypatch):
        monkeypatch.setattr(
            srv, "engine",
            _FakeEngine(_Decision(False, requires_approval=True,
                                  reason="onay gerek")))
        r = client.post("/api/social/post",
                        json={"platform": "instagram", "text": "merhaba"})
        assert r.status_code == 200
        j = r.json()
        assert j["requires_approval"] and j["pending"] >= 1
        assert not soc.posts  # onaylanmadan gönderilmez
        assert srv._pending_tools[-1]["kind"] == "social_post"

    def test_allowed_posts(self, client, soc, monkeypatch):
        monkeypatch.setattr(srv, "engine",
                            _FakeEngine(_Decision(True)))
        r = client.post("/api/social/post",
                        json={"platform": "instagram", "text": "merhaba"})
        assert r.status_code == 200 and r.json()["ok"]
        assert soc.posts and soc.posts[0][0] == "instagram"


class TestDrafts:
    def test_empty_when_no_store(self, client, soc):
        r = client.get("/api/social/drafts")
        assert r.status_code == 200 and r.json()["drafts"] == []
        assert client.get("/api/social/drafts/x").status_code == 404

    def test_edit_requires_draft_store(self, client, soc):
        r = client.post("/api/social/drafts/x/edit",
                        json={"edits": {}})
        assert r.status_code == 503

    def test_discard_requires_draft_store(self, client, soc):
        assert client.post("/api/social/drafts/x/discard").status_code \
            == 503

    def test_publish_requires_pipeline(self, client, soc):
        assert client.post("/api/social/drafts/x/publish").status_code \
            == 503


class TestDraftHardening:
    @pytest.fixture
    def store(self, tmp_path, monkeypatch):
        from marjio.core.social.drafts import DraftStore
        st = DraftStore(tmp_path)
        monkeypatch.setattr(srv, "draft_store", st)
        return st

    def _rec(self, store):
        return store.add({"topic": "test konusu",
                          "drafts": {"instagram": {"text": "metin"}},
                          "research": []})

    def test_char_limit_rejected_and_ok(self, client, soc, store):
        rec = self._rec(store)
        r = client.post(f"/api/social/drafts/{rec['id']}/edit",
                        json={"edits": {"instagram":
                                        {"text": "a" * 2201}}})
        assert r.status_code == 400 and "2200" in r.json()["detail"]
        r2 = client.post(f"/api/social/drafts/{rec['id']}/edit",
                         json={"edits": {"instagram":
                                         {"text": "kısa", "kind": "reel",
                                          "tags": ["x"]}}})
        assert r2.status_code == 200
        d = store.get(rec["id"])["drafts"]["instagram"]
        assert d["kind"] == "reel" and d["tags"] == ["x"]

    def test_duplicate(self, client, soc, store):
        rec = self._rec(store)
        r = client.post(f"/api/social/drafts/{rec['id']}/duplicate")
        assert r.status_code == 200
        new = r.json()["draft"]
        assert new["id"] != rec["id"]
        assert "kopya" in new["topic"]
        assert new["status"] == "taslak"
        assert len(store.list()) == 2

    def test_publish_async_and_status(self, client, soc, store,
                                      monkeypatch):
        import time
        from marjio.core.social.base import PostResult
        rec = self._rec(store)

        class _Pipe:
            def publish(self, drafts, approved=False, draft_id=None):
                res = {"instagram": PostResult(
                    True, "instagram", post_id="p1",
                    url="https://x.test/p1")}
                # Gerçek pipeline publish sonunda taslak durumunu
                # kapatır — taklit et
                if draft_id:
                    store.set_status(draft_id, "paylaşıldı",
                                     results={p: r.to_dict()
                                              for p, r in res.items()})
                return res

        monkeypatch.setattr(srv, "content_pipeline", _Pipe())
        monkeypatch.setattr(srv, "engine",
                            _FakeEngine(_Decision(True)))
        # publish-status boşken idle
        s0 = client.get(
            f"/api/social/drafts/{rec['id']}/publish-status").json()
        assert s0["status"] == "idle"
        r = client.post(f"/api/social/drafts/{rec['id']}/publish")
        assert r.status_code == 200 and r.json()["ok"]
        # arka plan işinin bitmesini bekle
        st = {}
        for _ in range(100):
            st = client.get(
                f"/api/social/drafts/{rec['id']}/publish-status").json()
            if st.get("status") in ("done", "error"):
                break
            time.sleep(0.05)
        assert st["status"] == "done"
        assert st["results"]["instagram"]["ok"]
        # taslak artık paylaşıldı — tekrar paylaşılamaz
        r2 = client.post(f"/api/social/drafts/{rec['id']}/publish")
        assert r2.status_code == 400
