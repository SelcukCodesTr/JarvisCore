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


class TestNightShift:
    def _setup(self, tmp_path, monkeypatch):
        import marjio.server.scheduler as sched
        from marjio.core import jobs
        from marjio.core.conversations import ConversationStore
        monkeypatch.setattr(sched, "_DAILY_NOTIFY_MEM", {})
        monkeypatch.setattr(srv, "_DAILY_NOTIFY_FILE",
                            tmp_path / "daily_notify.json")
        monkeypatch.setattr(srv, "conversations",
                            ConversationStore(tmp_path / "convs.json"))
        monkeypatch.setattr(srv, "_pending_tools", [])
        monkeypatch.setattr(jobs, "list_jobs", lambda limit=50: [])
        # Konsolidasyon gerçek bellek taramasın — testlerde kapalı
        srv.settings.update("night", {"memory_consolidate": False,
                                      "bench_refresh": False,
                                      "media_prune": False})
        return sched

    def test_outside_window_noop(self, client, tmp_path, monkeypatch):
        sched = self._setup(tmp_path, monkeypatch)
        sched._night_shift(hour=10)
        sched._night_shift(hour=1)
        # claim tüketilmedi — pencere içinde çalışabilir
        import marjio.core.loadwatch as lw
        monkeypatch.setattr(lw, "HIST_FILE",
                            tmp_path / "gpu_history.jsonl")
        sched._night_shift(hour=3)   # claim alır, iş yok → sessiz
        sched._night_shift(hour=4)   # claim dolu → tekrar yok

    def test_bench_queued_when_stale(self, client, tmp_path, monkeypatch):
        import marjio.server.scheduler as sched
        from marjio.core import jobs
        import marjio.server.routes.models as models_route
        self._setup(tmp_path, monkeypatch)
        srv.settings.update("night", {"memory_consolidate": False,
                                      "bench_refresh": True,
                                      "media_prune": False})
        # last_bench yok → bayat sayılır
        class M:
            backend = "gguf"
            def __init__(self, i): self.id = f"m{i}"
        class Inv:
            def all(self, enabled_only=False):
                return [M(1), M(2)]   # Pazar'da cap=4 olsa bile 2 kalır
        monkeypatch.setattr(srv, "models", Inv())
        calls = []
        monkeypatch.setattr(models_route, "_bench_run",
                            lambda ids, mt, progress=None:
                            calls.append(ids) or [])
        sched._night_shift(hour=3)
        import time as _t
        _t.sleep(0.6)   # daemon thread'in koşması için
        assert calls == [["m1", "m2"]]

    def test_bench_skipped_when_job_running(self, client, tmp_path,
                                            monkeypatch):
        import marjio.server.scheduler as sched
        from marjio.core import jobs
        self._setup(tmp_path, monkeypatch)
        srv.settings.update("night", {"memory_consolidate": False,
                                      "bench_refresh": True,
                                      "media_prune": False})
        monkeypatch.setattr(jobs, "list_jobs",
                            lambda limit=50: [{"status": "running"}])
        class M:
            backend = "gguf"
            def __init__(self, i): self.id = f"m{i}"
        class Inv:
            def all(self, enabled_only=False):
                return [M(1), M(2)]
        monkeypatch.setattr(srv, "models", Inv())
        import marjio.server.routes.models as models_route
        calls = []
        monkeypatch.setattr(models_route, "_bench_run",
                            lambda ids, mt, progress=None:
                            calls.append(ids) or [])
        sched._night_shift(hour=3)
        import time as _t
        _t.sleep(0.4)
        assert not calls


class TestRepairQueue:
    def _rq(self, tmp_path, monkeypatch):
        from marjio.core import repair_queue as rq_mod
        q = rq_mod.RepairQueue(tmp_path / "rq.json")
        monkeypatch.setattr(rq_mod, "repair_queue", q)
        return q

    def test_add_list_next_finish(self, client, tmp_path, monkeypatch):
        q = self._rq(tmp_path, monkeypatch)
        a = q.add("hata X'i düzelt", reason="test")
        q.add("ikinci görev")
        items = q.list()
        assert {i["prompt"] for i in items} == {"hata X'i düzelt",
                                               "ikinci görev"}
        nxt = q.next_pending()
        assert nxt["id"] == a["id"] or nxt["prompt"] == "hata X'i düzelt"
        q.finish(nxt["id"], True, "ok")
        done = q.list(status="done")
        assert len(done) == 1 and done[0]["note"] == "ok"
        # remove
        assert q.remove(items[1]["id"]) is True
        assert q.remove("yok") is False

    def test_api_roundtrip(self, client, tmp_path, monkeypatch):
        self._rq(tmp_path, monkeypatch)
        r = client.post("/api/repair-queue",
                        json={"prompt": "onar", "reason": "r"})
        assert r.status_code == 200 and r.json()["ok"]
        iid = r.json()["item"]["id"]
        lst = client.get("/api/repair-queue").json()["items"]
        assert lst and lst[0]["id"] == iid
        assert client.delete(f"/api/repair-queue/{iid}").status_code == 200
        assert client.delete(f"/api/repair-queue/{iid}").status_code == 404
        assert client.post("/api/repair-queue",
                           json={"prompt": "  "}).status_code == 400

    def test_night_shift_runs_queue(self, client, tmp_path, monkeypatch):
        import marjio.server.scheduler as sched
        from marjio.core import jobs, repair_queue as rq_mod
        self._rq(tmp_path, monkeypatch)
        monkeypatch.setattr(sched, "_DAILY_NOTIFY_MEM", {})
        monkeypatch.setattr(sched, "_DAILY_NOTIFY_FILE",
                            tmp_path / "dn.json")
        monkeypatch.setattr(jobs, "list_jobs", lambda limit=50: [])
        monkeypatch.setattr(sched, "DATA", tmp_path)  # _night_log
        srv.settings.update("night", {"memory_consolidate": False,
                                      "bench_refresh": False,
                                      "repair_queue": True,
                                      "media_prune": False})
        rq_mod.repair_queue.add("test onarım görevi")
        calls = []
        monkeypatch.setattr(sched, "_chat_impl",
                            lambda body: calls.append(body.message)
                            or {"reply": "düzeltildi"})
        sched._night_shift(hour=3)
        import time as _t
        _t.sleep(0.5)
        assert calls == ["test onarım görevi"]
        assert rq_mod.repair_queue.list(status="done")
        log = (tmp_path / "night_shift.jsonl").read_text(
            encoding="utf-8")
        assert "onarı" in log.lower() or "onar" in log.lower()


class TestWeeklyRollup:
    def test_counts(self, client):
        import marjio.server.scheduler as sched
        srv.journal.append("system", "normal kayıt")
        srv.journal.append("system", "bir hata oluştu")
        srv.journal.append("health", "Sağlıksız tur",
                           data={"level": "bad", "score": 30})
        out = sched._weekly_rollup()
        assert "kayıt" in out and "hata" in out and "sağlıksız" in out


class TestLevel4Suggestions:
    def _reset(self):
        import marjio.server.proactive as pro
        pro._suggest_cache["t"] = 0
        return pro

    def test_health_trend_chip(self, client):
        pro = self._reset()
        for _ in range(3):
            srv.journal.append("health", "Sağlıksız tur",
                               data={"level": "bad", "score": 30})
        items = pro._suggestions()
        assert any(i.get("icon") == "🩺" and "sağlıksız" in i["text"]
                   for i in items)

    def test_error_pattern_repair_chip(self, client):
        pro = self._reset()
        for _ in range(2):
            srv.journal.append("error_pattern", "Üst üste sağlıksız")
        items = pro._suggestions()
        chip = next((i for i in items if i.get("icon") == "🛠"), None)
        assert chip and chip.get("action") == "onarim_kuyrugu"
        assert chip.get("repair_prompt")

    def _hot_gpu(self, tmp_path, monkeypatch):
        import marjio.core.loadwatch as lw
        f = tmp_path / "gpu_history.jsonl"
        now = time.time()
        lines = []
        for d in (1, 2):
            for i in range(150):
                lines.append(json.dumps({
                    "ts": now - d * 86400 - i * 30,
                    "util": 90 if i < 40 else 30}) + "\n")
        f.write_text("".join(lines), encoding="utf-8")
        monkeypatch.setattr(lw, "HIST_FILE", f)

    def test_kosul_ekle_chip(self, client, tmp_path, monkeypatch):
        pro = self._reset()
        self._hot_gpu(tmp_path, monkeypatch)
        items = pro._suggestions()
        chip = next((i for i in items
                     if i.get("action") == "kosul_ekle"), None)
        assert chip, "kosul_ekle çipi yok"
        assert chip["kural"]["metrik"] == "gpu_util"
        assert chip["kural"]["deger"] == 85

    def test_kosul_ekle_dedup(self, client, tmp_path, monkeypatch):
        pro = self._reset()
        self._hot_gpu(tmp_path, monkeypatch)
        srv.settings.update("kosullar", {"rules": [
            {"metrik": "gpu_util", "op": ">", "deger": 90,
             "mesaj": "x"}]})
        items = pro._suggestions()
        assert not any(i.get("action") == "kosul_ekle"
                       for i in items)


class TestModelHealthTrendEndpoint:
    def test_endpoint(self, client, tmp_path, monkeypatch):
        import marjio.core.routing as R
        f = tmp_path / "hh.jsonl"
        f.write_text(
            '{"ts":%f,"model":"m1","healthy":true,'
            '"latency_ms":100}\n'
            '{"ts":%f,"model":"m1","healthy":false,'
            '"latency_ms":300}\n' % (time.time(), time.time()),
            encoding="utf-8")
        monkeypatch.setattr(R, "HEALTH_HIST_FILE", f)
        r = client.get("/api/models/health-trend?days=7")
        assert r.status_code == 200
        items = {i["model"]: i for i in r.json()["items"]}
        assert items["m1"]["n"] == 2 and items["m1"]["ok_rate"] == 0.5


class TestBenchLastEndpoint:
    def test_last_bench_roundtrip(self, client, tmp_path, monkeypatch):
        import marjio.server.routes.models as mr
        monkeypatch.setattr(mr._srv, "DATA", tmp_path)
        (tmp_path / "last_bench.json").write_text(json.dumps(
            {"ts": 1234.5, "results": [{"id": "m1", "ok": True,
                                       "tok_s": 42}]}),
            encoding="utf-8")
        r = client.get("/api/bench/last")
        assert r.status_code == 200
        d = r.json()
        assert d["ts"] == 1234.5 and d["results"][0]["tok_s"] == 42

    def test_last_bench_missing_file(self, client, tmp_path, monkeypatch):
        import marjio.server.routes.models as mr
        monkeypatch.setattr(mr._srv, "DATA", tmp_path)
        r = client.get("/api/bench/last")
        assert r.status_code == 200
        assert r.json() == {"ts": 0, "results": []}


class TestProceduresNoteFor:
    def test_note_for_and_recall(self, tmp_path):
        from marjio.core.procedures import Procedures
        store = tmp_path / "procedures.json"
        store.write_text(json.dumps({"procedures": {"p1": {
            "id": "p1", "title": "Yedek scripti",
            "message_sample": "proje yedeğini zip olarak al",
            "plan": ["adım1", "adım2"], "uses": 4,
            "project_id": None}}}), encoding="utf-8")
        p = Procedures(store)
        hit = p.recall("proje yedeğini zip olarak al")
        assert hit and hit["procedure"]["id"] == "p1"
        note = p.note_for(hit)
        assert "Yedek scripti" in note and "adım1" in note
        # güçlü eşleşme → onay sorusu önerisi
        assert "uygulayayım mı" in note
        # recall_note geriye uyumlu çalışmaya devam eder
        assert "Prosedürel bellek" in (p.recall_note(
            "proje yedeğini zip olarak al") or "")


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


class TestMediaNightPrune:
    def test_prune_runs_and_logs(self, client, tmp_path, monkeypatch):
        import os
        import marjio.server.scheduler as sched
        from marjio.core import jobs, media_janitor as mj
        monkeypatch.setattr(sched, "_DAILY_NOTIFY_MEM", {})
        monkeypatch.setattr(srv, "_DAILY_NOTIFY_FILE",
                            tmp_path / "dn.json")
        monkeypatch.setattr(sched, "DATA", tmp_path)
        monkeypatch.setattr(srv, "_pending_tools", [])
        monkeypatch.setattr(jobs, "list_jobs", lambda limit=50: [])
        srv.settings.update("night", {
            "memory_consolidate": False, "bench_refresh": False,
            "repair_queue": False, "media_prune": True})
        root = tmp_path / "out"
        root.mkdir()
        old = root / "eski.mp4"
        old.write_bytes(b"x")
        ts = time.time() - 40 * 86400
        os.utime(old, (ts, ts))
        monkeypatch.setattr(mj, "OUT_ROOTS", [root])
        freed = []

        class _M:
            def comfyui_free(self):
                freed.append(1)
                return {"ok": True}
        monkeypatch.setattr(srv, "media", _M())
        sched._night_shift(hour=3)
        assert (root / "_arsiv" / "eski.mp4").exists()
        assert freed == [1]           # ComfyUI /free da çağrıldı
        log = (tmp_path / "night_shift.jsonl").read_text(
            encoding="utf-8")
        assert "Medya arşivi" in log

    def test_prune_disabled_noop(self, client, tmp_path, monkeypatch):
        import marjio.server.scheduler as sched
        from marjio.core import jobs, media_janitor as mj
        monkeypatch.setattr(sched, "_DAILY_NOTIFY_MEM", {})
        monkeypatch.setattr(srv, "_DAILY_NOTIFY_FILE",
                            tmp_path / "dn.json")
        monkeypatch.setattr(sched, "DATA", tmp_path)
        monkeypatch.setattr(srv, "_pending_tools", [])
        monkeypatch.setattr(jobs, "list_jobs", lambda limit=50: [])
        srv.settings.update("night", {
            "memory_consolidate": False, "bench_refresh": False,
            "repair_queue": False, "media_prune": False})
        root = tmp_path / "out"
        root.mkdir()
        old = root / "eski.mp4"
        old.write_bytes(b"x")
        import os
        ts = time.time() - 40 * 86400
        os.utime(old, (ts, ts))
        monkeypatch.setattr(mj, "OUT_ROOTS", [root])
        sched._night_shift(hour=3)
        assert not (root / "_arsiv").exists()   # dokunulmadı


class TestMediaSuggestionChips:
    def _reset(self):
        import marjio.server.proactive as pro
        pro._suggest_cache["t"] = 0
        return pro

    def _media_stub(self, reachable):
        class _M:
            def status(self):
                return {"image": {"ready": True, "engine": "comfyui",
                                  "reachable": reachable,
                                  "autostart": True}}
        return _M()

    def test_comfy_down_chip(self, client, monkeypatch):
        pro = self._reset()
        monkeypatch.setattr(srv, "media", self._media_stub(False))
        items = pro._suggestions()
        assert any(i.get("action") == "comfy_start" for i in items)

    def test_comfy_up_no_chip(self, client, monkeypatch):
        pro = self._reset()
        monkeypatch.setattr(srv, "media", self._media_stub(True))
        items = pro._suggestions()
        assert not any(i.get("action") == "comfy_start"
                       for i in items)

    def test_disk_full_chip(self, client, tmp_path, monkeypatch):
        pro = self._reset()

        class _M:
            def status(self):
                return {"image": {"ready": False}}
        monkeypatch.setattr(srv, "media", _M())
        import shutil
        from types import SimpleNamespace
        monkeypatch.setattr(
            shutil, "disk_usage",
            lambda p: SimpleNamespace(free=10 * 1024**3))
        from marjio.core import media_janitor as mj
        monkeypatch.setattr(mj, "MEDIA_ROOT", tmp_path)
        monkeypatch.setattr(mj, "disk_stats",
                            lambda: {"files": 9,
                                     "bytes": 50 * 1024**3})
        monkeypatch.setattr(mj, "_DISK_CACHE", {"t": 0.0, "stats": {}})
        items = pro._suggestions()
        chip = next((i for i in items
                     if i.get("action") == "medya_prune"), None)
        assert chip and "Disk" in chip["text"]

    def test_disk_ok_no_chip(self, client, monkeypatch):
        pro = self._reset()

        class _M:
            def status(self):
                return {"image": {"ready": False}}
        monkeypatch.setattr(srv, "media", _M())
        import shutil
        from types import SimpleNamespace
        monkeypatch.setattr(
            shutil, "disk_usage",
            lambda p: SimpleNamespace(free=500 * 1024**3))
        items = pro._suggestions()
        assert not any(i.get("action") == "medya_prune"
                       for i in items)


class TestVoiceQuietHours:
    def test_quiet_window(self, client):
        import time as _t
        import marjio.server.scheduler as sched
        srv.settings.update("media", {"voice_quiet": "23:00-08:00"})
        st = lambda h, m: _t.struct_time(
            (2026, 1, 1, h, m, 0, 3, 1, -1))
        assert sched._voice_quiet_now(st(23, 30)) is True
        assert sched._voice_quiet_now(st(3, 0)) is True    # wrap gece
        assert sched._voice_quiet_now(st(12, 0)) is False
        # boş spec → asla sessiz değil
        srv.settings.update("media", {"voice_quiet": ""})
        assert sched._voice_quiet_now(st(3, 0)) is False
        # bozuk spec → güvenli taraf: çalmaya izin ver
        srv.settings.update("media", {"voice_quiet": "gece"})
        assert sched._voice_quiet_now(st(3, 0)) is False


class TestProjectDigest:
    def _setup(self, tmp_path, monkeypatch):
        import marjio.server.scheduler as sched
        from marjio.core import jobs
        from marjio.core.conversations import ConversationStore
        from marjio.core.workspace import WorkspaceRegistry
        monkeypatch.setattr(sched, "_DAILY_NOTIFY_MEM", {})
        monkeypatch.setattr(srv, "_DAILY_NOTIFY_FILE",
                            tmp_path / "daily_notify.json")
        monkeypatch.setattr(srv, "conversations",
                            ConversationStore(tmp_path / "convs.json"))
        monkeypatch.setattr(srv, "workspaces",
                            WorkspaceRegistry(tmp_path / "ws.json"))
        monkeypatch.setattr(jobs, "list_jobs", lambda limit=50: [])
        srv.settings.update("night", {
            "memory_consolidate": False, "bench_refresh": False,
            "media_prune": False, "repair_queue": False,
            "project_digest": True})
        return sched

    def test_night_project_lines(self, client, tmp_path, monkeypatch):
        sched = self._setup(tmp_path, monkeypatch)
        p = srv.workspaces.create_project("GeceProje",
                                          str(tmp_path / "gp"))
        for _ in range(3):
            srv.journal.append("file_change", "Dosya yazıldı",
                               data={"project_id": p["id"]})
        # yarım görev avcısı — checkpoint meta'sındaki [Proje] etiketi
        monkeypatch.setattr(
            sched, "_unfinished_checkpoints",
            lambda limit=4: ["api refactor [GeceProje]"])
        sched._night_shift(hour=3)
        log = (tmp_path / "night_shift.jsonl").read_text(
            encoding="utf-8")
        assert "GeceProje" in log and "olay" in log
        assert "yarım görev" in log

    def test_digest_disabled(self, client, tmp_path, monkeypatch):
        sched = self._setup(tmp_path, monkeypatch)
        srv.settings.update("night", {"project_digest": False})
        p = srv.workspaces.create_project("Sessiz", str(tmp_path / "s"))
        for _ in range(3):
            srv.journal.append("system", "kayıt",
                               data={"project_id": p["id"]})
        sched._night_shift(hour=3)
        logp = tmp_path / "night_shift.jsonl"
        log = logp.read_text(encoding="utf-8") if logp.exists() else ""
        assert "Sessiz" not in log


class TestRiskyProjectChip:
    def _reset(self):
        import marjio.server.proactive as pro
        pro._suggest_cache["t"] = 0
        return pro

    def test_risky_project_chip(self, client, tmp_path, monkeypatch):
        pro = self._reset()
        from marjio.core.workspace import WorkspaceRegistry
        ws = WorkspaceRegistry(tmp_path / "ws.json")
        monkeypatch.setattr(srv, "workspaces", ws)
        p = ws.create_project("Riskli", str(tmp_path / "r"))
        # 8 hata → skor ~24 (<40) + aktivite >0
        for _ in range(8):
            srv.journal.append("system", "bir hata oluştu",
                               data={"project_id": p["id"]})
        items = pro._suggestions()
        chip = next((i for i in items
                     if i.get("action") == "projeler"), None)
        assert chip, "riskli proje çipi yok"
        assert chip.get("project_id") == p["id"]
        assert "Riskli" in chip["text"]

    def test_healthy_project_no_chip(self, client, tmp_path, monkeypatch):
        pro = self._reset()
        from marjio.core.workspace import WorkspaceRegistry
        ws = WorkspaceRegistry(tmp_path / "ws.json")
        monkeypatch.setattr(srv, "workspaces", ws)
        p = ws.create_project("Saglikli", str(tmp_path / "s"))
        for _ in range(20):
            srv.journal.append("file_change", "Dosya yazıldı",
                               data={"project_id": p["id"],
                                     "path": "x.py"})
        items = pro._suggestions()
        assert not any(i.get("action") == "projeler"
                       and i.get("project_id") == p["id"]
                       for i in items)


class TestSettingsChurnChip:
    def _reset(self):
        import marjio.server.proactive as pro
        pro._suggest_cache["t"] = 0
        return pro

    def test_settings_churn_chip(self, client):
        pro = self._reset()
        for _ in range(3):
            srv.journal.append(
                "settings", "Ayar güncellendi: ui",
                data={"group": "ui",
                      "applied": {"density": "kompakt"}})
        items = pro._suggestions()
        chip = next((i for i in items
                     if i.get("action") == "ayarlar"), None)
        assert chip, "ayar-dalgalanması öneri çipi yok"
        assert "ui.density" in chip["text"]

    def test_churn_needs_three(self, client):
        pro = self._reset()
        for _ in range(2):
            srv.journal.append(
                "settings", "Ayar güncellendi: ui",
                data={"group": "ui",
                      "applied": {"density": "kompakt"}})
        items = pro._suggestions()
        assert not any(i.get("action") == "ayarlar" for i in items)

    def test_old_entries_ignored(self, client):
        pro = self._reset()
        old = time.time() - 40 * 86400
        # append() ts kabul etmez — eski kayıtları ham JSONL ile yaz
        with srv.journal.path.open("a", encoding="utf-8") as f:
            for _ in range(4):
                f.write(json.dumps({
                    "ts": old, "kind": "settings", "actor": "marjio",
                    "summary": "Ayar güncellendi: ui",
                    "data": {"group": "ui",
                             "applied": {"density": "kompakt"}},
                }, ensure_ascii=False) + "\n")
        items = pro._suggestions()
        assert not any(i.get("action") == "ayarlar" for i in items)
