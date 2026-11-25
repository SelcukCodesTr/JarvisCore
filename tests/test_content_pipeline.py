"""İçerik Hattı testleri — pipeline üretimi, taslak ayrıştırma,
publish/materialize akışı ve content_post chat niyeti."""

from __future__ import annotations

import pytest

from jarviscore.core.social.base import PostContent, PostResult
from jarviscore.core.social.credentials import CredentialStore
from jarviscore.core.social.pipeline import ContentPipeline
from jarviscore.core.social.service import SocialService


class _FakeSearch:
    def search(self, query, limit=5, **kw):
        return [{"title": "Test başlık", "url": "https://x/1",
                 "snippet": "kısa özet metni"}]


class _FakeSocial:
    """SocialService yerine — post çağrılarını kaydeder."""

    def __init__(self):
        self.calls = []

    def post(self, platform, content, *, approved=False):
        self.calls.append((platform, content, approved))
        return PostResult(True, platform, post_id="pid-1",
                          url=f"https://{platform}/p/1")


class _FakeMedia:
    def __init__(self, done=True):
        self.jobs = {"job1": {"status": "done" if done else "running"}}
        self.generated = []

    def generate_image(self, prompt, **kw):
        self.generated.append(prompt)
        return {"ok": True, "job_id": "job1", "out": "/tmp/img.png"}

    def job_status(self, job_id):
        return self.jobs.get(job_id, {})


def _chat_fn(platform_text_map=None):
    def fn(messages):
        user = messages[-1]["content"]
        if "youtube" in user.lower():
            return ("Başlık: Test Başlığı\n"
                    "Açıklama: Kısa açıklama #tag1 #tag2")
        return "Harika bir caption! #etiket1 #etiket2"
    return fn


class TestPipelineProduce:
    def test_produce_all_platforms(self, tmp_path):
        cs = CredentialStore(tmp_path)
        social = SocialService(tmp_path)
        pipe = ContentPipeline(social, search=_FakeSearch(),
                               chat_fn=_chat_fn())
        pack = pipe.produce("yapay zekâ", ["instagram", "youtube"])
        assert set(pack["drafts"]) == {"instagram", "youtube"}
        assert pack["research"], "araştırma notu bekleniyor"
        ig = pack["drafts"]["instagram"]
        assert "caption" in ig["text"]
        assert "etiket1" in ig["tags"]
        yt = pack["drafts"]["youtube"]
        assert yt["title"] == "Test Başlığı"
        assert "açıklama" in yt["text"].lower()
        assert yt["needs_video"] is True

    def test_unknown_platform_filtered(self, tmp_path):
        pipe = ContentPipeline(SocialService(tmp_path),
                               chat_fn=_chat_fn())
        with pytest.raises(ValueError):
            pipe.produce("konu", ["myspace"])

    def test_empty_topic_rejected(self, tmp_path):
        pipe = ContentPipeline(SocialService(tmp_path),
                               chat_fn=_chat_fn())
        with pytest.raises(ValueError):
            pipe.produce("   ", ["instagram"])

    def test_no_chat_fn_falls_back(self, tmp_path):
        pipe = ContentPipeline(SocialService(tmp_path),
                               search=_FakeSearch())
        pack = pipe.produce("konu", ["instagram"])
        # chat_fn yok → caption "" → topic'a düşer
        assert pack["drafts"]["instagram"]["text"] == "konu"

    def test_image_job_attached_to_drafts(self, tmp_path):
        media = _FakeMedia(done=True)
        pipe = ContentPipeline(SocialService(tmp_path),
                               chat_fn=_chat_fn(), media=media)
        pack = pipe.produce("manzara", ["instagram"], with_image=True)
        assert pack["image"]["job_id"] == "job1"
        assert media.generated, "görsel üretimi tetiklenmedi"
        d = pack["drafts"]["instagram"]
        assert d["_image_job"] == "job1"


class TestPipelinePublish:
    def test_publish_calls_social_per_platform(self, tmp_path):
        fake = _FakeSocial()
        pipe = ContentPipeline(fake, chat_fn=_chat_fn())
        pack = pipe.produce("konu", ["instagram", "youtube"])
        results = pipe.publish(pack["drafts"], approved=True)
        assert set(results) == {"instagram", "youtube"}
        assert all(r.ok for r in results.values())
        assert len(fake.calls) == 2
        assert all(c[2] is True for c in fake.calls)  # approved=True

    def test_materialize_waits_for_image(self, tmp_path):
        media = _FakeMedia(done=True)
        fake = _FakeSocial()
        pipe = ContentPipeline(fake, chat_fn=_chat_fn(), media=media)
        pack = pipe.produce("konu", ["instagram"], with_image=True)
        draft = pack["drafts"]["instagram"]
        pipe.materialize(draft, timeout=5)
        # job 'done' ama dosya /tmp/img.png yok → media_paths boş kalır
        # (gerçek ortamda Path.exists kontrolü)
        assert "_image_job" not in draft

    def test_materialize_failed_job_clears(self, tmp_path):
        media = _FakeMedia(done=False)
        media.jobs["job1"]["status"] = "failed"
        pipe = ContentPipeline(SocialService(tmp_path),
                               chat_fn=_chat_fn(), media=media)
        pack = pipe.produce("konu", ["instagram"], with_image=True)
        draft = pipe.materialize(pack["drafts"]["instagram"],
                                 timeout=1)
        assert "_image_job" not in draft


# ---------- content_post chat niyeti ----------------------------------------

class _FakeEngine:
    def __init__(self, allowed=False, approval=True):
        self._allowed = allowed
        self._approval = approval

    def evaluate(self, action):
        class D:
            pass
        d = D()
        d.allowed = self._allowed
        d.requires_approval = self._approval
        d.reason = "onay gerekli"
        d.risk = "yüksek"
        d.matched_rule = "always-approval:social_post"
        return d


class TestContentPostIntent:
    @pytest.fixture
    def impl(self, monkeypatch):
        from jarviscore.server import app as srv
        from jarviscore.server.routes.chat import _impl
        monkeypatch.setattr(_impl, "_pending_tools", [])
        monkeypatch.setattr(_impl, "_pending_save", lambda: None)
        monkeypatch.setattr(srv, "_journal_decision", lambda *a, **k: None)
        return _impl, srv

    def _pipe(self):
        return ContentPipeline(_FakeSocial(), chat_fn=_chat_fn())

    def test_immediate_produce_pending(self, impl, monkeypatch):
        i, srv = impl
        monkeypatch.setattr(i, "engine", _FakeEngine(allowed=False))
        monkeypatch.setattr(srv, "content_pipeline", self._pipe(),
                            raising=False)
        out = i._content_post_intent(
            {"tool": "content_post", "topic": "yapay zekâ",
             "platforms": ["instagram"]})
        assert "taslak" in out["reply"].lower() or \
            "İçerik" in out["reply"]
        assert i._pending_tools, "onay kuyruğuna düşmedi"
        kw = i._pending_tools[0]
        assert kw["kind"] == "content_post"
        assert "instagram" in kw["drafts"]

    def test_schedule_creates_reminder_pending(self, impl, monkeypatch):
        i, srv = impl
        monkeypatch.setattr(i, "engine", _FakeEngine(allowed=False))
        monkeypatch.setattr(srv, "content_pipeline", self._pipe(),
                            raising=False)
        out = i._content_post_intent(
            {"tool": "content_post", "topic": "teknoloji",
             "platforms": "instagram, youtube",
             "schedule": {"type": "daily", "time": "18:00"}})
        assert "Zamanlanmış" in out["reply"]
        kw = i._pending_tools[0]
        assert kw["kind"] == "reminder"
        sched = kw["spec"]["schedule"]
        assert sched["action"] == "content"
        assert sched["topic"] == "teknoloji"
        assert sched["platforms"] == ["instagram", "youtube"]

    def test_missing_topic(self, impl):
        i, srv = impl
        out = i._content_post_intent({"tool": "content_post"})
        assert "Konu" in out["reply"] or "içerik" in out["reply"].lower()


# ---------- DraftStore + pipeline entegrasyonu -------------------------------

class TestDraftStore:
    def test_roundtrip_and_status(self, tmp_path):
        from jarviscore.core.social.drafts import DraftStore
        ds = DraftStore(tmp_path)
        pack = {"topic": "test", "drafts": {"instagram": {"text": "x"}},
                "image": None, "research": []}
        rec = ds.add(pack)
        assert rec["id"] and rec["status"] == "taslak"
        assert ds.get(rec["id"])["topic"] == "test"
        ds.set_status(rec["id"], "paylaşıldı",
                      results={"instagram": {"ok": True}})
        assert ds.get(rec["id"])["status"] == "paylaşıldı"
        assert ds.list(status="taslak") == []
        assert len(ds.list()) == 1

    def test_edit_draft(self, tmp_path):
        from jarviscore.core.social.drafts import DraftStore
        ds = DraftStore(tmp_path)
        rec = ds.add({"topic": "t",
                      "drafts": {"instagram": {"text": "eski"}}})
        assert ds.edit_draft(rec["id"], "instagram",
                             {"text": "yeni"})
        assert ds.get(rec["id"])["drafts"]["instagram"]["text"] == "yeni"
        assert not ds.edit_draft(rec["id"], "youtube", {"text": "x"})

    def test_produce_saves_draft_id(self, tmp_path):
        from jarviscore.core.social.drafts import DraftStore
        ds = DraftStore(tmp_path)
        pipe = ContentPipeline(SocialService(tmp_path),
                               chat_fn=_chat_fn(), drafts=ds)
        pack = pipe.produce("konu", ["instagram"])
        assert pack.get("draft_id")
        rec = ds.get(pack["draft_id"])
        assert rec["topic"] == "konu"
        assert "instagram" in rec["drafts"]

    def test_publish_marks_status(self, tmp_path):
        from jarviscore.core.social.drafts import DraftStore
        ds = DraftStore(tmp_path)
        fake = _FakeSocial()
        pipe = ContentPipeline(fake, chat_fn=_chat_fn(), drafts=ds)
        pack = pipe.produce("konu", ["instagram"])
        results = pipe.publish(pack["drafts"], approved=True,
                               draft_id=pack["draft_id"])
        assert all(r.ok for r in results.values())
        rec = ds.get(pack["draft_id"])
        assert rec["status"] == "paylaşıldı"
        assert rec["results"]["instagram"]["ok"] is True
