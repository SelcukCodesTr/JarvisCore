"""Seviye-1 otonomi: sabah brifingi + yeni öneri sinyalleri."""
import json
import time

import pytest
from fastapi.testclient import TestClient

import marjio.server.app as srv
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


class TestMorningBrief:
    def _setup(self, tmp_path, monkeypatch):
        import marjio.server.scheduler as sched
        from marjio.core import jobs
        from marjio.core.conversations import ConversationStore
        monkeypatch.setattr(sched, "_DAILY_NOTIFY_MEM", {})
        monkeypatch.setattr(srv, "_DAILY_NOTIFY_FILE",
                            tmp_path / "daily_notify.json")
        monkeypatch.setattr(srv, "conversations",
                            ConversationStore(tmp_path / "convs.json"))
        fired = []
        monkeypatch.setattr(srv.reminders, "notify",
                            lambda *a, **k: fired.append((a, k)))
        monkeypatch.setattr(srv, "_proactive_context",
                            lambda: ["📅 toplantı 14:00", "☔ yağmur"])
        monkeypatch.setattr(jobs, "list_jobs",
                            lambda limit=50: [])
        return sched, fired

    def test_fires_in_window_once(self, client, tmp_path, monkeypatch):
        sched, fired = self._setup(tmp_path, monkeypatch)
        sched._maybe_morning_brief(hour=9)
        sched._maybe_morning_brief(hour=9)   # aynı gün ikinci kez yok
        assert len(fired) == 1
        title, body = fired[0][0][0], fired[0][0][1]
        assert "Günaydın" in title
        assert "toplantı 14:00" in body
        assert fired[0][1].get("kind") == "briefing"
        # brifing aynı zamanda kalıcı sohbete kart olarak düşer
        convs = srv.conversations.list()
        card = next((c for c in convs
                     if "Günaydın" in (c.get("title") or "")), None)
        assert card, "brifing sohbet kartı oluşmadı"
        msgs = srv.conversations.get(card["id"])["messages"]
        assert any("toplantı 14:00" in m["content"] for m in msgs)

    def test_outside_window_no_claim(self, client, tmp_path, monkeypatch):
        sched, fired = self._setup(tmp_path, monkeypatch)
        sched._maybe_morning_brief(hour=23)  # gece — ateşlemez
        sched._maybe_morning_brief(hour=3)
        assert not fired
        # pencere dışı claim tüketmez — sabah hâlâ ateşleyebilir
        sched._maybe_morning_brief(hour=8)
        assert len(fired) == 1

    def test_interrupted_jobs_in_body(self, client, tmp_path, monkeypatch):
        sched, fired = self._setup(tmp_path, monkeypatch)
        from marjio.core import jobs
        monkeypatch.setattr(jobs, "list_jobs", lambda limit=50: [
            {"status": "interrupted"}, {"status": "done"},
            {"status": "interrupted"}])
        sched._maybe_morning_brief(hour=10)
        assert "2 arka plan işi yarıda kaldı" in fired[0][0][1]


class TestNewSuggestions:
    def _reset_cache(self):
        import marjio.server.proactive as pro
        pro._suggest_cache["t"] = 0
        return pro

    def test_model_down_chip(self, client, monkeypatch):
        pro = self._reset_cache()
        monkeypatch.setattr(srv.llm, "status",
                            lambda: {"reachable": False})
        items = pro._suggestions()
        chip = next((i for i in items
                     if i.get("action") == "modeller"
                     and "kapalı" in i.get("text", "")), None)
        assert chip, "model-kapalı öneri çipi yok"

    def test_model_up_no_chip(self, client, monkeypatch):
        pro = self._reset_cache()
        monkeypatch.setattr(srv.llm, "status",
                            lambda: {"reachable": True})
        items = pro._suggestions()
        assert not any(i.get("action") == "modeller"
                       and "kapalı" in i.get("text", "")
                       for i in items)

    def test_testwatch_red_chip(self, client, tmp_path, monkeypatch):
        pro = self._reset_cache()
        from marjio.core import testwatch as tw
        store = tmp_path / "last_tests.json"
        store.write_text(json.dumps({"k": {
            "ts": time.time(), "ok": False,
            "summary": "2 kaldı",
            "suspects": ["src/a.py", "src/b.py"],
        }}), encoding="utf-8")
        monkeypatch.setattr(tw, "STORE", store)
        items = pro._suggestions()
        chip = next((i for i in items
                     if i.get("icon") == "🧪"), None)
        assert chip, "test-kırmızı öneri çipi yok"
        assert "src/a.py" in chip["text"]
        assert "incele" in chip.get("prompt", "")

    def test_testwatch_green_no_chip(self, client, tmp_path, monkeypatch):
        pro = self._reset_cache()
        from marjio.core import testwatch as tw
        store = tmp_path / "last_tests.json"
        store.write_text(json.dumps({"k": {
            "ts": time.time(), "ok": True, "summary": "10 geçti",
        }}), encoding="utf-8")
        monkeypatch.setattr(tw, "STORE", store)
        items = pro._suggestions()
        assert not any(i.get("icon") == "🧪" for i in items)


class TestNightlyRoutine:
    def _setup(self, tmp_path, monkeypatch):
        import marjio.server.scheduler as sched
        from marjio.core import jobs
        from marjio.core.conversations import ConversationStore
        import marjio.core.loadwatch as lw
        monkeypatch.setattr(sched, "_DAILY_NOTIFY_MEM", {})
        monkeypatch.setattr(srv, "_DAILY_NOTIFY_FILE",
                            tmp_path / "daily_notify.json")
        monkeypatch.setattr(srv, "conversations",
                            ConversationStore(tmp_path / "convs.json"))
        monkeypatch.setattr(srv, "_pending_tools", [])
        monkeypatch.setattr(lw, "HIST_FILE",
                            tmp_path / "gpu_history.jsonl")
        monkeypatch.setattr(jobs, "list_jobs", lambda limit=50: [])
        return sched

    def _gpu_file(self, tmp_path, monkeypatch, hot_days=2):
        """7 günlük örnekler: her gün ~%20 doygun."""
        import marjio.core.loadwatch as lw
        f = tmp_path / "gpu_history.jsonl"
        now = time.time()
        lines = []
        for d in range(1, hot_days + 1):
            base = now - d * 86400
            for i in range(150):
                hot = i < 30
                lines.append(json.dumps({
                    "ts": base - i * 30,
                    "util": 90 if hot else 40,
                    "temp_c": 60}) + "\n")
        f.write_text("".join(lines), encoding="utf-8")
        monkeypatch.setattr(lw, "HIST_FILE", f)
        return f

    def test_digest_written_in_window(self, client, tmp_path, monkeypatch):
        sched = self._setup(tmp_path, monkeypatch)
        self._gpu_file(tmp_path, monkeypatch, hot_days=2)
        srv.journal.append("system", "Condition: gpu_util > 85 (x)")
        for _ in range(2):
            srv.journal.append("system", "Condition: gpu_util > 85 (x)")
        sched._maybe_nightly_routine(hour=3)
        dg = json.loads((tmp_path / "nightly_digest.json")
                        .read_text(encoding="utf-8"))
        assert dg["lines"], "digest boş"
        assert any("GPU" in l for l in dg["lines"])
        assert any("Koşul" in l for l in dg["lines"])
        # ikinci çağrı aynı gün tekrar yazmaz
        sched._maybe_nightly_routine(hour=4)
        assert json.loads((tmp_path / "nightly_digest.json")
                          .read_text(encoding="utf-8"))["lines"] == \
            dg["lines"]

    def test_outside_window_no_digest(self, client, tmp_path, monkeypatch):
        sched = self._setup(tmp_path, monkeypatch)
        self._gpu_file(tmp_path, monkeypatch)
        sched._maybe_nightly_routine(hour=10)
        assert not (tmp_path / "nightly_digest.json").exists()

    def test_brief_includes_digest(self, client, tmp_path, monkeypatch):
        sched = self._setup(tmp_path, monkeypatch)
        fired = []
        monkeypatch.setattr(srv.reminders, "notify",
                            lambda *a, **k: fired.append((a, k)))
        monkeypatch.setattr(srv, "_proactive_context", lambda: [])
        (tmp_path / "nightly_digest.json").write_text(json.dumps({
            "date": time.strftime("%Y-%m-%d"),
            "lines": ["GPU son 7 günde sık doygundu"]}),
            encoding="utf-8")
        sched._maybe_morning_brief(hour=9)
        assert len(fired) == 1
        assert "GPU son 7 günde" in fired[0][0][1]

    def test_pending_and_checkpoint_lines(self, client, tmp_path,
                                          monkeypatch):
        sched = self._setup(tmp_path, monkeypatch)
        srv._pending_tools.append({"id": "p1"})
        sched._maybe_nightly_routine(hour=3)
        dg = json.loads((tmp_path / "nightly_digest.json")
                        .read_text(encoding="utf-8"))
        assert any("onay bekliyor" in l for l in dg["lines"])


class TestLoadwatchHistory:
    def test_prune_and_hot_stats(self, tmp_path, monkeypatch):
        import marjio.core.loadwatch as lw
        f = tmp_path / "gpu_history.jsonl"
        now = time.time()
        lines = []
        for i in range(10):  # 8 gün önce — budanır
            lines.append(json.dumps({"ts": now - 8 * 86400 - i,
                                     "util": 99}) + "\n")
        for i in range(20):  # dün — kalır
            lines.append(json.dumps({"ts": now - 86400 - i * 30,
                                     "util": 90 if i < 5 else 30}) + "\n")
        f.write_text("".join(lines), encoding="utf-8")
        monkeypatch.setattr(lw, "HIST_FILE", f)
        kept = lw.prune_history(7)
        assert kept == 20
        st = lw.hot_stats(7)
        assert st["samples"] == 20 and st["hot"] == 5
        assert st["hot_days"] == 1


class TestHealthTrend:
    def test_buckets_and_cache(self, client):
        import marjio.server.routes.system as sysr
        sysr._HEALTH_TREND_CACHE.update({"t": 0.0, "data": None})
        srv.journal.append("health", "Sağlıksız tur",
                           data={"level": "bad", "score": 40})
        srv.journal.append("health", "Sağlıksız tur",
                           data={"level": "warn", "score": 70})
        srv.journal.append("system", "alakasız kayıt")
        r = client.get("/api/health/trend?hours=24")
        assert r.status_code == 200
        body = r.json()
        assert body["hours"] == 24 and len(body["items"]) == 24
        assert sum(i["n"] for i in body["items"]) == 2
        assert sum(i["bad"] for i in body["items"]) == 1
        # cache dolu — ikinci istek aynı veriyi döner
        r2 = client.get("/api/health/trend?hours=24")
        assert r2.json() == body


class TestBenchFreshness:
    def _reset(self):
        import marjio.server.proactive as pro
        pro._suggest_cache["t"] = 0
        return pro

    @staticmethod
    def _inv(n=3):
        class M:
            backend = "gguf"
        class Inv:
            def all(self, enabled_only=False):
                return [M() for _ in range(n)]
        return Inv()

    def test_never_bench_chip(self, client, monkeypatch):
        pro = self._reset()
        monkeypatch.setattr(srv, "models", self._inv())
        items = pro._suggestions()
        assert any(i.get("icon") == "🧮"
                   and "kıyaslanmadı" in i.get("text", "")
                   for i in items)

    def test_fresh_bench_no_chip(self, client, tmp_path, monkeypatch):
        pro = self._reset()
        monkeypatch.setattr(srv, "models", self._inv())
        (tmp_path / "last_bench.json").write_text(
            json.dumps({"ts": time.time()}), encoding="utf-8")
        items = pro._suggestions()
        assert not any(i.get("icon") == "🧮" for i in items)

    def test_stale_bench_chip(self, client, tmp_path, monkeypatch):
        pro = self._reset()
        monkeypatch.setattr(srv, "models", self._inv())
        (tmp_path / "last_bench.json").write_text(json.dumps(
            {"ts": time.time() - 10 * 86400}), encoding="utf-8")
        items = pro._suggestions()
        chip = next((i for i in items if i.get("icon") == "🧮"), None)
        assert chip and "10 gün" in chip["text"]


class TestToolHealthNote:
    def test_note_and_cache(self, client, monkeypatch):
        import marjio.server.proactive as pro
        calls = []

        def fake(top=1):
            calls.append(top)
            return [("write_file", 7, 12)]

        monkeypatch.setattr(pro, "_tool_health", fake)
        pro._tool_health_cache["t"] = 0
        note = pro._tool_health_note()
        assert "write_file" in note and "7/12" in note
        assert pro._tool_health_note() == note
        assert len(calls) == 1   # 5 dk önbellek — ikinci çağrı taramaz
