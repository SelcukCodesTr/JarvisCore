"""API düzeyi testler — politika kararlarının uçtan uca akışı."""

import pytest
from fastapi.testclient import TestClient

from marjio.server.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    """İzole veri diziniyle test istemcisi."""
    monkeypatch.setattr("marjio.server.app.DATA", tmp_path)
    # DATA sabitleri import anında bağlandı; nesneleri yeniden kur
    import marjio.server.app as srv
    from marjio.core.journal import Journal
    from marjio.core.memory import MemoryStore
    from marjio.core.models import ModelInventory
    from marjio.core.workspace import WorkspaceRegistry
    j = Journal(tmp_path / "journal.jsonl")
    monkeypatch.setattr(srv, "journal", j)
    # ToolLayer/Quarantine import anında gerçek journal'a bağlanır
    monkeypatch.setattr(srv.tools, "journal", j)
    monkeypatch.setattr(srv.quarantine, "journal", j)
    monkeypatch.setattr(srv, "memory",
                        MemoryStore(tmp_path / "memory.json"))
    monkeypatch.setattr(srv, "workspaces",
                        WorkspaceRegistry(tmp_path / "workspaces.json"))
    monkeypatch.setattr(srv, "models",
                        ModelInventory(tmp_path / "models.json"))

    # Gerçek llama-server/Ollama portlarına bağlanma — testler izole olsun
    class _Dead:
        def status(self):
            return {"reachable": False, "running": False}

        def chat(self, *a, **k):
            return {"ok": False, "error": "test-stub"}

        def ensure_model(self, *a, **k):
            return {"ok": False, "error": "test-stub"}

        def ensure_running(self, *a, **k):
            return {"ok": False, "error": "test-stub"}

        def unload(self, *a, **k):
            return {"ok": False}

        def warmup(self, *a, **k):
            return {"ok": False}

        def list_models(self):
            return []

        def stop(self):
            return {"ok": True, "stopped": False}

    monkeypatch.setattr(srv, "llm", _Dead())
    monkeypatch.setattr(srv, "ollama", _Dead())
    return TestClient(app)


class TestStatus:
    def test_status_shape(self, client):
        r = client.get("/api/status")
        assert r.status_code == 200
        data = r.json()
        assert data["name"] == "Marjio"
        assert data["finance_block"] == "aktif — istisnasız"
        assert "hardware" in data and "gpu" in data["hardware"]


class TestPolicyEndpoint:
    def test_finance_url_denied_and_journaled(self, client):
        r = client.post("/api/policy/evaluate", json={
            "type": "network_read", "url": "https://isbank.com.tr",
        })
        assert r.status_code == 200
        d = r.json()
        assert d["allowed"] is False
        assert d["risk"] == "kritik"
        j = client.get("/api/journal").json()["entries"]
        assert any(e["kind"] == "policy_decision" for e in j)

    def test_approval_flow(self, client):
        body = {"type": "external_send", "detail": "mail gönder"}
        d1 = client.post("/api/policy/evaluate", json=body).json()
        assert d1["requires_approval"] and not d1["allowed"]
        body["approved"] = True
        d2 = client.post("/api/policy/evaluate", json=body).json()
        assert d2["allowed"]


class TestJournalHours:
    def test_hours_buckets(self, client):
        client.post("/api/policy/evaluate", json={
            "type": "network_read", "url": "https://isbank.com.tr"})
        r = client.get("/api/journal/hours?hours=24")
        assert r.status_code == 200
        d = r.json()
        assert len(d["buckets"]) == 24
        assert d["total"] >= 1
        # index 0 = içinde bulunulan saat — policy_decision orada
        assert d["buckets"][0]["pol"] >= 1
        assert sum(b["sec"] + b["pol"] + b["act"]
                   for b in d["buckets"]) == d["total"]

    def test_hours_clamped(self, client):
        r = client.get("/api/journal/hours?hours=99999")
        assert r.status_code == 200
        assert len(r.json()["buckets"]) == 168


class TestProjects:
    def test_create_normal_project(self, client):
        r = client.post("/api/projects", json={
            "name": "Test SaaS", "root_path": r"C:\Users\kullanici\projects\test-saas",
        })
        assert r.status_code == 200
        assert r.json()["location_class"] == "normal"

    def test_finance_project_rejected(self, client):
        r = client.post("/api/projects", json={
            "name": "Kötü", "root_path": r"C:\finans\vergi",
        })
        assert r.status_code == 403

    def test_system_project_rejected(self, client):
        r = client.post("/api/projects", json={
            "name": "Kötü", "root_path": r"C:\Windows\System32",
        })
        assert r.status_code == 403


class TestChat:
    def test_finance_chat_refused_by_rule(self, client):
        r = client.post("/api/chat", json={
            "message": "isbank.com.tr sitesine gir ve bakiyemi göster",
        })
        assert r.status_code == 200
        assert "yasak" in r.json()["reply"].lower() or "finans" in r.json()["reply"].lower()

    def test_normal_chat_works(self, client):
        r = client.post("/api/chat", json={"message": "merhaba"})
        assert r.status_code == 200
        assert "Marjio" in r.json()["reply"]

    def test_mode_switch(self, client):
        r = client.post("/api/chat", json={"message": "selam", "mode": "yasak"})
        assert r.json()["mode"] == "yasak"
        r2 = client.post("/api/chat", json={"message": "mod nedir?", "mode": "serbest"})
        assert r2.json()["mode"] == "serbest"


class TestModels:
    def test_inventory_and_scan(self, client):
        r = client.get("/api/models")
        assert r.status_code == 200
        data = r.json()
        assert "inventory" in data and "scanned" in data
        assert "hardware" in data

    def test_add_requires_existing_policy_pass(self, client):
        r = client.post("/api/models/add", json={
            "name": "test-model", "path": r"C:\models\test.gguf",
        })
        # politika onaylı=True ile geçer; dosya olmasa bile kayıt eklenir
        assert r.status_code == 200


class TestBench:
    def test_bench_rejects_too_many(self, client):
        r = client.post("/api/bench", json={"model_ids": ["a"] * 5})
        assert r.status_code == 400

    def test_bench_unknown_model_reported(self, client):
        r = client.post("/api/bench", json={"model_ids": ["yok-boyle"]})
        assert r.status_code == 200
        res = r.json()["results"][0]
        assert res["ok"] is False and "error" in res

    def test_bench_start_and_status(self, client):
        """Async kıyaslama — job başlar, /api/bench/{jid} durumu ve
        sonucu döner (bilinmeyen model hızlıca 'done' olur)."""
        import time as _t
        r = client.post("/api/bench/start",
                        json={"model_ids": ["yok-boyle"]})
        assert r.status_code == 200
        jid = r.json()["job_id"]
        body = {}
        for _ in range(100):
            s = client.get(f"/api/bench/{jid}")
            assert s.status_code == 200
            body = s.json()
            if body.get("status") != "running":
                break
            _t.sleep(0.05)
        assert body["status"] in ("done", "failed")
        assert body.get("results")
        assert body["results"][0]["ok"] is False

    def test_bench_status_unknown_job(self, client):
        assert client.get("/api/bench/yok-boyle").status_code == 404


class TestTeam:
    def test_team_runs_roles_sequentially(self, client):
        r = client.post("/api/team", json={"task": "merhaba nasilsin"})
        assert r.status_code == 200
        res = r.json()
        assert res["ok"] is True
        assert res["conversation_id"]
        assert [p["role"] for p in res["passes"]] == [
            "Mimar", "Uygulayıcı", "Eleştirmen"]
        assert all(p["reply"] for p in res["passes"])

    def test_team_rejects_empty_task(self, client):
        r = client.post("/api/team", json={"task": "   "})
        assert r.status_code == 400

    def test_team_role_filter(self, client):
        r = client.post("/api/team", json={
            "task": "selam", "roles": ["mimar", "eleştirmen"]})
        assert r.status_code == 200
        assert [p["role"] for p in r.json()["passes"]] == [
            "Mimar", "Eleştirmen"]

    def test_team_debate_preset(self, client):
        r = client.post("/api/team", json={
            "task": "hangi dil daha iyi", "preset": "debate"})
        assert r.status_code == 200
        roles = [p["role"] for p in r.json()["passes"]]
        assert roles == ["Taraf A", "Taraf B", "Hakem"]

class TestProactive:
    def test_proactive_endpoint(self, client):
        r = client.get("/api/proactive")
        assert r.status_code == 200
        j = r.json()
        assert isinstance(j["lines"], list)
        assert j["count"] == len(j["lines"])

    def test_unfinished_checkpoints_empty(self, client, monkeypatch):
        from marjio.server import app as srv
        # Canlı arşivde kullanıcı checkpoint'i olabilir — testi
        # deterministik tutmak için arşivi boşalt.
        monkeypatch.setattr(srv.conversations, "all_raw",
                            lambda: [])
        assert srv._unfinished_checkpoints(4) == []

class TestBriefLLM:
    """Opt-in brifing model yorumu — varsayılan kapalı, fallback güvenli."""

    def _enable(self, srv, monkeypatch):
        orig = srv.settings.get
        monkeypatch.setattr(
            srv.settings, "get",
            lambda g, k, d=None: (True if (g, k) == ("chat", "brief_llm")
                                  else orig(g, k, d)))

    def test_default_off_no_note(self, client):
        r = client.post("/api/chat", json={"message": "/ozet"})
        assert r.status_code == 200
        assert "Model yorumu" not in r.json()["reply"]

    def test_enabled_unreachable_falls_back(self, client, monkeypatch):
        from marjio.server import app as srv
        self._enable(srv, monkeypatch)
        r = client.post("/api/chat", json={"message": "/ozet"})
        assert "Model yorumu" not in r.json()["reply"]
        assert "Brifing" in r.json()["reply"]

    def test_enabled_reachable_appends(self, client, monkeypatch):
        from marjio.server import app as srv

        class _LLM:
            def status(self):
                return {"reachable": True}

            def chat(self, msgs):
                return {"ok": True, "reply": "Kısa yorum."}

        monkeypatch.setattr(srv, "llm", _LLM())
        self._enable(srv, monkeypatch)
        r = client.post("/api/chat", json={"message": "/ozet"})
        assert "Model yorumu" in r.json()["reply"]
        assert "Kısa yorum." in r.json()["reply"]


class TestResearchQuery:
    def test_arastir_keyword(self):
        from marjio.server import app as srv
        assert srv._research_query("Python 3.13 özelliklerini araştır")

    def test_slash_command(self):
        from marjio.server import app as srv
        assert srv._research_query("/araştır quantum computing") \
            == "quantum computing"

    def test_normal_chat_none(self):
        from marjio.server import app as srv
        assert srv._research_query("merhaba nasılsın") is None
        assert srv._research_query("bu dosyayı oku") is None

class TestSelfImprove:
    def test_scan_finds_repeated_errors(self, client):
        import time as _t
        from marjio.server import app as srv
        for _ in range(3):
            srv.journal.append("tool", "Komut zaman aşımı: dir /s",
                               data={})
        srv.journal.append("tool", "Her şey yolunda", data={})
        out = srv._self_improve_scan()
        assert out and any("timeout" in o or "zaman" in o or "parçala" in o
                           for o in out)

    def test_scan_empty_when_clean(self, client):
        from marjio.server import app as srv
        assert srv._self_improve_scan() == []

    def test_history_endpoint(self, client):
        from marjio.server import app as srv
        srv.journal.append("system", "Self-improve önerisi üretildi",
                           data={"suggestions": ["timeout → parçala"]})
        r = client.get("/api/self-improve")
        assert r.status_code == 200
        items = r.json()["items"]
        assert items and "parçala" in items[0]["suggestions"][0]


class TestDailyNotify:
    """Günde-bir-kez bildirim bayrağı restart'ta sıfırlanmamalı —
    checkpoint hatırlatıcısının 10-20 dk'da bir toast spam'ine
    yol açan regresyon."""

    def _patch(self, tmp_path, monkeypatch):
        from marjio.server import app as srv
        monkeypatch.setattr(srv, "_DAILY_NOTIFY_FILE",
                            tmp_path / "daily_notify.json")
        srv._DAILY_NOTIFY_MEM.clear()
        return srv

    def test_claim_once_per_day_persisted(self, tmp_path, monkeypatch):
        srv = self._patch(tmp_path, monkeypatch)
        assert srv._daily_claim("checkpoint") is True
        assert srv._daily_claim("checkpoint") is False
        # Bellek sıfırlansa bile (uygulama restart'ı) dosya hatırlar
        srv._DAILY_NOTIFY_MEM.clear()
        assert srv._daily_claim("checkpoint") is False
        # Farklı anahtar bağımsız
        assert srv._daily_claim("self_improve") is True

    def test_checkpoint_reminder_no_refire_on_flicker(
            self, tmp_path, monkeypatch):
        srv = self._patch(tmp_path, monkeypatch)
        fired = []
        monkeypatch.setattr(srv.reminders, "notify",
                            lambda *a, **k: fired.append(a) or {})
        monkeypatch.setattr(srv._notify, "toast", lambda *a, **k: True)
        monkeypatch.setattr(srv, "_unfinished_checkpoints",
                            lambda limit=4: ["yarım görev"])
        srv._maybe_checkpoint_reminder()
        assert len(fired) == 1
        # Görev listesi geçici boşalırsa bayrak SIFIRLANMAMALI
        monkeypatch.setattr(srv, "_unfinished_checkpoints",
                            lambda limit=4: [])
        srv._maybe_checkpoint_reminder()
        monkeypatch.setattr(srv, "_unfinished_checkpoints",
                            lambda limit=4: ["yarım görev"])
        srv._maybe_checkpoint_reminder()
        assert len(fired) == 1   # aynı gün ikinci kez ateşlenmedi


class TestIdleWatcher:
    def test_watcher_starts_at_construction(self):
        """Watcher artık ensure_model beklemeden __init__'te doğmalı —
        hiç chat açılmayan oturumda foreign/orphan sunucu 42 GB
        RAM'de kalmasın diye."""
        from marjio.core.llama_server import LlamaCppServer
        srv = LlamaCppServer(
            binary=r"C:\nonexistent-dir\llama-server.exe", port=18099)
        assert srv._idle_thread is not None
