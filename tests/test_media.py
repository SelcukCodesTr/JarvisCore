"""Medya servisi ve uç nokta testleri — alt süreç mock'lanır."""

import pytest
from fastapi.testclient import TestClient

import marjio.server.app as srv
from marjio.server.app import app
from marjio.core.media import MediaService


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

    class _FakeMedia:
        def __init__(self):
            self.calls = []

        def status(self):
            return {"available": True,
                    "cli": {"ok": True, "whisper_ready": True,
                            "piper_ready": True}}

        def transcribe(self, path, language=None):
            self.calls.append(("stt", path, language))
            return {"ok": True, "text": "merhaba dünya",
                    "language": "tr", "language_probability": 0.99,
                    "duration": 1.2}

        def synthesize(self, text, out_path=None, voice=None):
            self.calls.append(("tts", text, out_path))
            return {"ok": True, "path": out_path or "out.wav",
                    "bytes": 12345}

        def generate_video(self, prompt, **kw):
            return {"ok": True, "job_id": "abc123", "status": "running",
                    "out": "out.mp4"}

        def generate_image(self, prompt, **kw):
            self.calls.append(("img", prompt, kw))
            if getattr(self, "fail_vram_once", False):
                self.fail_vram_once = False
                return {"ok": False,
                        "error": "Yetersiz VRAM: 100 MB boş"}
            n = len([c for c in self.calls if c[0] == "img"])
            return {"ok": True, "job_id": f"img{n:03d}",
                    "status": "running", "out": f"img{n}.png"}

        def comfyui_free(self):
            self.calls.append(("free",))
            return {"ok": True}

        def comfyui_ensure_started(self, timeout=180):
            return {"ok": True, "status": "reachable"}

        @staticmethod
        def parse_batch(text):
            from marjio.core.media import MediaService
            return MediaService.parse_batch(text)

        def job_status(self, job_id):
            if job_id != "abc123":
                return None
            return {"id": job_id, "status": "done",
                    "result": {"ok": True, "path": "out.mp4"}}

        def video_status(self):
            return {"jobs": {}}

    monkeypatch.setattr(srv, "media", _FakeMedia())
    return TestClient(app)


class TestMediaEndpoints:
    def test_media_status(self, client):
        r = client.get("/api/media/status")
        assert r.status_code == 200
        assert r.json()["available"] is True

    def test_transcribe_ok(self, client, tmp_path):
        wav = tmp_path / "ses.wav"
        wav.write_bytes(b"RIFF" + b"\x00" * 100)
        r = client.post("/api/media/transcribe",
                        json={"path": str(wav), "language": "tr"})
        assert r.status_code == 200
        assert r.json()["text"] == "merhaba dünya"

    def test_transcribe_missing_file(self, client):
        r = client.post("/api/media/transcribe",
                        json={"path": "C:/yok/boyle.wav"})
        assert r.status_code == 404

    def test_tts_ok(self, client):
        r = client.post("/api/media/tts",
                        json={"text": "Merhaba", "out_path": "C:/out/a.wav"})
        assert r.status_code == 200
        assert r.json()["ok"] is True

    def test_video_starts_job(self, client):
        r = client.post("/api/media/video",
                        json={"prompt": "a cat on a desk", "frames": 17})
        assert r.status_code == 200
        assert r.json()["job_id"] == "abc123"

    def test_konus_command(self, client):
        r = client.post("/api/chat",
                        json={"message": "/konus Merhaba dunya"})
        assert r.status_code == 200
        data = r.json()
        assert data["backend"] == "medya"
        assert "Ses üretildi" in data["reply"]

    def test_dinle_command_missing_file(self, client):
        r = client.post("/api/chat",
                        json={"message": "/dinle C:\\yok\\boyle.wav"})
        assert r.status_code == 200
        assert "bulunamadı" in r.json()["reply"]

    def test_dinle_command_ok(self, client, tmp_path):
        wav = tmp_path / "a.wav"
        wav.write_bytes(b"RIFF" + b"\x00" * 50)
        r = client.post("/api/chat",
                        json={"message": f"/dinle {wav}"})
        assert r.status_code == 200
        assert "merhaba dünya" in r.json()["reply"]

    def test_video_command_not_ready(self, client):
        # FakeMedia.status video.ready=False döner
        r = client.post("/api/chat",
                        json={"message": "/video bir kedi"})
        assert r.status_code == 200
        assert "henüz hazır değil" in r.json()["reply"]

    def test_video_job_status(self, client):
        r = client.get("/api/media/video/abc123")
        assert r.status_code == 200
        assert r.json()["status"] == "done"
        assert client.get("/api/media/video/yok").status_code == 404

    def test_image_single_job(self, client):
        r = client.post("/api/media/image", json={"prompt": "bir kedi"})
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] is True and d["count"] == 1
        assert d["jobs"][0]["job_id"] == "img001"

    def test_image_batch_count(self, client):
        r = client.post("/api/media/image",
                        json={"prompt": "gün batımı", "count": 3})
        assert r.status_code == 200
        d = r.json()
        assert d["count"] == 3 and len(d["jobs"]) == 3
        # her varyasyonda seed farklılaşır
        seeds = [j.get("seed") for j in d["jobs"]]
        assert len(set(seeds)) == 3

    def test_image_count_clamped(self, client):
        r = client.post("/api/media/image",
                        json={"prompt": "x", "count": 99})
        assert r.status_code == 200
        assert r.json()["count"] == 8     # üst sınır 8

    def test_image_vram_retry(self, client):
        srv.media.fail_vram_once = True
        r = client.post("/api/media/image", json={"prompt": "deneme"})
        assert r.status_code == 200
        assert r.json()["count"] == 1          # retry sonrası başarılı
        assert ("free",) in srv.media.calls    # comfy-free çağrıldı

    def test_comfy_start_endpoint(self, client):
        r = client.post("/api/media/comfy-start")
        assert r.status_code == 200
        assert r.json()["ok"] is True

    def test_history_and_prune_endpoints(self, client, tmp_path,
                                         monkeypatch):
        from marjio.core import media_janitor as mj
        monkeypatch.setattr(mj, "HIST_FILE", tmp_path / "mh.jsonl")
        mj.record({"id": "j1", "kind": "image", "status": "done",
                   "prompt": "test görsel", "out": "o.png",
                   "started_at": 1.0, "finished_at": 3.5,
                   "params": {"steps": 8}})
        h = client.get("/api/media/history").json()["items"]
        assert h and h[0]["prompt"] == "test görsel"
        assert h[0]["duration_s"] == 2.5
        # prune — gerçek köklere dokunmasın
        root = tmp_path / "out"
        root.mkdir()
        old = root / "eski.png"
        old.write_bytes(b"x")
        import os, time as _t
        _t_old = _t.time() - 40 * 86400
        os.utime(old, (_t_old, _t_old))
        monkeypatch.setattr(mj, "OUT_ROOTS", [root])
        monkeypatch.setattr(mj, "_DISK_CACHE", {"t": 0.0, "stats": {}})
        pr = client.post("/api/media/prune").json()
        assert pr["moved"] == 1
        assert (root / "_arsiv" / "eski.png").exists()


class TestMediaOutputs:
    def test_multi_root_and_cache(self, client, tmp_path, monkeypatch):
        import marjio.server.routes.media as mr
        from marjio.core import media_janitor as mj
        r1 = tmp_path / "out"
        r2 = tmp_path / "audio" / "out"
        r3 = tmp_path / "video" / "out"
        for r in (r1, r2, r3):
            r.mkdir(parents=True)
        (r1 / "a.png").write_bytes(b"x")
        (r2 / "b.wav").write_bytes(b"y")
        monkeypatch.setattr(mj, "OUT_ROOTS", [r1, r2, r3])
        monkeypatch.setattr(mr, "_OUT_CACHE", {"t": 0.0, "items": []})
        d = client.get("/api/media/outputs").json()
        assert {i["name"] for i in d["items"]} == {"a.png", "b.wav"}
        # 15sn cache — yeni dosya hemen görünmez
        (r3 / "c.mp4").write_bytes(b"z")
        d2 = client.get("/api/media/outputs").json()
        assert "c.mp4" not in {i["name"] for i in d2["items"]}
        mr._OUT_CACHE["t"] = 0.0      # cache dolunca tazelenir
        d3 = client.get("/api/media/outputs").json()
        assert "c.mp4" in {i["name"] for i in d3["items"]}
        # stats bilançosu da döner
        assert d3["stats"]["files"] == 3

    def test_video_thumb_field(self, client, tmp_path, monkeypatch):
        import marjio.server.routes.media as mr
        from marjio.core import media_janitor as mj
        r1 = tmp_path / "out"
        r1.mkdir(parents=True)
        (r1 / "v.mp4").write_bytes(b"v")
        (r1 / "v.thumb.jpg").write_bytes(b"t")
        (r1 / "a.png").write_bytes(b"x")
        monkeypatch.setattr(mj, "OUT_ROOTS", [r1])
        monkeypatch.setattr(mr, "_OUT_CACHE", {"t": 0.0, "items": []})
        d = client.get("/api/media/outputs").json()
        items = {i["name"]: i for i in d["items"]}
        assert items["v.mp4"].get("thumb", "").endswith("v.thumb.jpg")
        assert "thumb" not in items["a.png"]


class TestMediaJanitor:
    def _setup(self, tmp_path, monkeypatch):
        from marjio.core import media_janitor as mj
        monkeypatch.setattr(mj, "HIST_FILE", tmp_path / "mh.jsonl")
        monkeypatch.setattr(mj, "OUT_ROOTS", [tmp_path / "out"])
        monkeypatch.setattr(mj, "_DISK_CACHE", {"t": 0.0, "stats": {}})
        return mj

    def test_record_recent_suggest(self, tmp_path, monkeypatch):
        mj = self._setup(tmp_path, monkeypatch)
        mj.record({"id": "a", "kind": "video", "status": "done",
                   "prompt": "gün batımı sahilinde dalgalar",
                   "out": "v.mp4", "started_at": 10.0,
                   "finished_at": 250.0,
                   "params": {"frames": 49, "steps": 30}})
        mj.record({"id": "b", "kind": "video", "status": "error",
                   "prompt": "başka şey", "out": "",
                   "started_at": 1.0, "finished_at": 2.0})
        recent = mj.recent(10)
        assert len(recent) == 2
        assert recent[0]["prompt"] == "başka şey"   # yeniden eskiye
        # benzer prompt → parametre önerisi (hata kaydı atlanır)
        sug = mj.suggest("gün batımı sahilinde martılar")
        assert sug and sug["params"]["frames"] == 49
        assert sug["duration_s"] == 240.0
        # kind filtresi — image aranıyorsa video önerilmez
        assert mj.suggest("gün batımı", kind="image") is None
        # az token → öneri yok
        assert mj.suggest("ev") is None

    def test_prune_moves_only_old(self, tmp_path, monkeypatch):
        mj = self._setup(tmp_path, monkeypatch)
        root = tmp_path / "out"
        root.mkdir()
        old = root / "eski.mp4"
        new = root / "yeni.mp4"
        old.write_bytes(b"o"); new.write_bytes(b"n")
        import os, time as _t
        old_ts = _t.time() - 40 * 86400
        os.utime(old, (old_ts, old_ts))
        res = mj.prune(30)
        assert res["moved"] == 1 and res["errors"] == 0
        assert (root / "_arsiv" / "eski.mp4").exists()
        assert new.exists()
        # ikinci çalıştırma — _arsiv tekrar taranmaz
        assert mj.prune(30)["moved"] == 0
        # dry_run sayar ama taşımaz
        (root / "eski2.mp4").write_bytes(b"x")
        os.utime(root / "eski2.mp4", (old_ts, old_ts))
        assert mj.prune(30, dry_run=True)["moved"] == 1
        assert (root / "eski2.mp4").exists()

    def test_disk_stats(self, tmp_path, monkeypatch):
        mj = self._setup(tmp_path, monkeypatch)
        root = tmp_path / "out"
        (root / "_arsiv").mkdir(parents=True)
        (root / "a.png").write_bytes(b"12345")
        (root / "_arsiv" / "b.png").write_bytes(b"x" * 100)
        st = mj.disk_stats()
        assert st["files"] == 1 and st["bytes"] == 5  # _arsiv hariç


class TestParseBatch:
    def test_patterns(self):
        from marjio.core.media import MediaService as MS
        assert MS.parse_batch("5 varyasyon kedi") == ("kedi", 5)
        assert MS.parse_batch("3 farklı versiyon neon şehir") == \
            ("neon şehir", 3)
        assert MS.parse_batch("2 adet logo") == ("logo", 2)
        assert MS.parse_batch("bir kedi") == ("bir kedi", 1)
        assert MS.parse_batch("10 varyasyon x")[1] == 8   # tavan 8
        assert MS.parse_batch("   ") == ("", 1)


class TestPromptSuffix:
    def test_image_suffix_applied(self, monkeypatch):
        svc = MediaService(python="python", cli="cli.py")
        svc.defaults = {"image_prompt_suffix": ", highly detailed"}
        seen = {}

        def fake(prompt, **kw):
            seen["prompt"] = prompt
            return {"ok": True, "job_id": "x"}
        monkeypatch.setattr(svc, "comfyui_ensure_started",
                            lambda **k: {"ok": True})
        monkeypatch.setattr(svc, "_free_vram_mb", lambda: 16 * 1024)
        monkeypatch.setattr(
            "marjio.core.models.LlamaCppServer._free_ram_mb",
            staticmethod(lambda: 64 * 1024))
        # job thread'i gerçek subprocess açmasın
        monkeypatch.setattr(svc, "_video_worker",
                            lambda *a: None)
        monkeypatch.setattr("marjio.core.taskqueue.queue.enqueue",
                            lambda *a, **k: {"id": "t"})
        res = svc.generate_image("bir kedi")
        assert res["ok"]
        # prompt jobs dict'ine suffix'li yazıldı — worker argümanları
        # doğrudan generate_image içinde args listesine girer
        job = svc._jobs[res["job_id"]]
        assert job["prompt"].endswith(", highly detailed")

    def test_empty_suffix_untouched(self, monkeypatch):
        svc = MediaService(python="python", cli="cli.py")
        svc.defaults = {"image_prompt_suffix": ""}
        monkeypatch.setattr(svc, "comfyui_ensure_started",
                            lambda **k: {"ok": True})
        monkeypatch.setattr(svc, "_free_vram_mb", lambda: 16 * 1024)
        monkeypatch.setattr(
            "marjio.core.models.LlamaCppServer._free_ram_mb",
            staticmethod(lambda: 64 * 1024))
        monkeypatch.setattr(svc, "_video_worker", lambda *a: None)
        monkeypatch.setattr("marjio.core.taskqueue.queue.enqueue",
                            lambda *a, **k: {"id": "t"})
        res = svc.generate_image("düz prompt")
        assert svc._jobs[res["job_id"]]["prompt"] == "düz prompt"


class TestMediaServiceUnit:
    def test_unavailable_environment(self, tmp_path):
        svc = MediaService(python=str(tmp_path / "yok.exe"),
                           cli=str(tmp_path / "yok.py"))
        assert svc.available() is False
        res = svc.transcribe("x.wav")
        assert res["ok"] is False
        assert "ortam" in res["error"]

    def test_parse_result_line(self, tmp_path, monkeypatch):
        svc = MediaService(python="python", cli="cli.py")
        monkeypatch.setattr(svc, "available", lambda: True)

        class _P:
            returncode = 0
            stdout = 'log satırı\n__JC_RESULT__{"ok": true, "text": "selam"}\n'
            stderr = ""

        monkeypatch.setattr("subprocess.run", lambda *a, **k: _P())
        res = svc._run(["stt", "a.wav"])
        assert res == {"ok": True, "text": "selam"}

    def test_video_job_lifecycle(self, tmp_path, monkeypatch):
        svc = MediaService(python="python", cli="cli.py")
        monkeypatch.setattr(svc, "available", lambda: True)
        monkeypatch.setattr(svc, "_free_vram_mb", lambda: 12 * 1024)
        # RAM kontrolü ortama bağlı — test makinede boş RAM az olabilir
        from marjio.core.models import LlamaCppServer
        monkeypatch.setattr(LlamaCppServer, "_free_ram_mb",
                            staticmethod(lambda: 64 * 1024))

        class _Proc:
            def __init__(self):
                self.stdout = iter([
                    '__JC_PROGRESS__{"step": 1, "total": 2}\n',
                    '__JC_RESULT__{"ok": true, "path": "v.mp4"}\n'])
            def wait(self, timeout=None):
                return 0

        monkeypatch.setattr("subprocess.Popen", lambda *a, **k: _Proc())
        out = svc.generate_video("test prompt", frames=17)
        jid = out["job_id"]
        # worker thread'i bekle
        import time
        for _ in range(50):
            job = svc.job_status(jid)
            if job and job["status"] == "done":
                break
            time.sleep(0.05)
        assert svc.job_status(jid)["status"] == "done"
        assert svc.job_status(jid)["result"]["ok"] is True
        assert svc.job_status("yok") is None

    def test_video_blocked_low_vram(self, monkeypatch):
        svc = MediaService(python="python", cli="cli.py")
        monkeypatch.setattr(svc, "_free_vram_mb", lambda: 1024)
        res = svc.generate_video("test")
        assert res["ok"] is False
        assert "VRAM" in res["error"]
        assert svc.job_status(res.get("job_id", "x")) is None


class TestVoiceDedupPersist:
    def test_dedup_state_persists_to_disk(self, tmp_path, monkeypatch):
        import marjio.server.voice as vm
        import marjio.server.app as srv
        # journal.path'in yanına state dosyası yazılır
        monkeypatch.setattr(vm, "_VOICE_RECENT", {})
        monkeypatch.setattr(vm, "_VOICE_STATE_LOADED", False)
        state_file = tmp_path / "voice_recent.json"
        monkeypatch.setattr(vm, "_voice_state_path",
                            lambda: state_file)
        calls = []

        class _M:
            def synthesize(self, text, out_path=None, voice=None):
                calls.append(text)
                return {"ok": True}

        monkeypatch.setattr(vm, "media", _M())
        monkeypatch.setattr(vm, "_tts_voice", lambda: "v")
        monkeypatch.setattr(vm, "_muted", lambda: False)  # testi bilinçli aç
        # Popen'u sustur
        monkeypatch.setattr(vm.subprocess, "Popen",
                            lambda *a, **k: None)
        vm.voice_say("test metni", "say")
        assert state_file.exists()
        # restart simülasyonu: bellek sıfırla, dosyadan yükle
        monkeypatch.setattr(vm, "_VOICE_RECENT", {})
        monkeypatch.setattr(vm, "_VOICE_STATE_LOADED", False)
        vm.voice_say("test metni", "say")   # aynı metin → atlanmalı
        assert len(calls) == 1
