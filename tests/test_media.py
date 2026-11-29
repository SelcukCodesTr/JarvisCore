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


class TestMediaOutputs:
    def test_multi_root_and_cache(self, client, tmp_path, monkeypatch):
        import marjio.server.routes.media as mr
        r1 = tmp_path / "out"
        r2 = tmp_path / "audio" / "out"
        r3 = tmp_path / "video" / "out"
        for r in (r1, r2, r3):
            r.mkdir(parents=True)
        (r1 / "a.png").write_bytes(b"x")
        (r2 / "b.wav").write_bytes(b"y")
        monkeypatch.setattr(mr, "_OUT_ROOTS", [r1, r2, r3])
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
