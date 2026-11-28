"""Model katmanı testleri — envanter + Ollama köprüsü (ağ çağrıları mock'lu)."""

import time

import pytest

from marjio.core.models import LlamaCppServer, ModelInventory, OllamaServer


@pytest.fixture
def inventory(tmp_path):
    return ModelInventory(tmp_path / "models.json")


class TestInventory:
    def test_add_ollama_record(self, inventory):
        rec = inventory.add(
            "ornith-122b", "ollama://ornith-122b:latest",
            size_bytes=54_286_852_534, backend="ollama",
            runtime_ref="ollama://ornith-122b:latest",
            notes="qwen35moe 124.6B",
        )
        assert rec.backend == "ollama"
        assert rec.size_bytes == 54_286_852_534
        assert inventory.get(rec.id).enabled is False

    def test_enable_disable(self, inventory):
        rec = inventory.add("m1", "p", backend="ollama",
                            runtime_ref="ollama://m1:latest")
        assert inventory.set_enabled(rec.id, True)
        assert inventory.all(enabled_only=True)[0].id == rec.id
        assert inventory.set_enabled(rec.id, False)
        assert inventory.all(enabled_only=True) == []

    def test_remove(self, inventory):
        rec = inventory.add("m1", "p")
        assert inventory.remove(rec.id)
        assert inventory.get(rec.id) is None

    def test_scan_directory_finds_gguf(self, tmp_path, inventory):
        (tmp_path / "model-a.gguf").write_bytes(b"x" * 100)
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "model-b.gguf").write_bytes(b"y" * 50)
        found = inventory.scan_directory(tmp_path)
        assert len(found) == 2
        assert all(f.source == "scanned" and not f.enabled for f in found)
        # Tarama envanteri kirletmez
        assert inventory.all() == []

    def test_missing_file_is_passive_with_reason(self, inventory, tmp_path):
        rec = inventory.add("silinen", str(tmp_path / "yok.gguf"))
        inventory.set_enabled(rec.id, True)
        d = inventory.get(rec.id).to_dict()
        assert d["state"] == "missing"
        assert "dosya bulunamadı" in d["missing_reason"]

    def test_disabled_record_reports_disabled(self, inventory, tmp_path):
        f = tmp_path / "var.gguf"
        f.write_bytes(b"x")
        rec = inventory.add("kapali", str(f))
        d = rec.to_dict()
        assert d["state"] == "disabled"
        assert d["missing_reason"] == "devre dışı"

    def test_missing_shards_detected(self, inventory, tmp_path):
        # 3 shard'dan 2'si var — eksik parça raporlanmalı
        for i in (1, 3):
            (tmp_path / f"m-0000{i}-of-00003.gguf").write_bytes(b"x")
        rec = inventory.add(
            "m", str(tmp_path / "m-00001-of-00003.gguf"))
        d = rec.to_dict()
        assert d["state"] == "incomplete"
        assert "m-00002-of-00003.gguf" in d["missing_reason"]

    def test_annotate_scanned_marks_inventory_and_fit(
            self, inventory, tmp_path):
        f = tmp_path / "coder-next.gguf"
        f.write_bytes(b"x" * 100)
        rec = inventory.add("coder-next", str(f))
        found = inventory.scan_directory(tmp_path)
        out = inventory.annotate_scanned(
            found, ram_gb=64, vram_gb=12, overcommit=False)
        assert len(out) == 1
        d = out[0]
        assert d["in_inventory"] is True
        assert d["inventory_id"] == rec.id
        assert d["suggested_tasks"] == ["kod"]
        assert d["suggested_profile"] == "derin"

    def test_annotate_scanned_warns_oversized(self, inventory, tmp_path):
        f = tmp_path / "huge.gguf"
        f.write_bytes(b"x" * 100)
        # scan_directory gerçek boyutu okur — küçük dosya;
        # fit testini büyük sanal kayıtla yapamayız, o yüzden
        # annotate'te size'ı elle şişiriyoruz
        found = inventory.scan_directory(tmp_path)
        found[0].size_bytes = 200 * 1024 ** 3
        out = inventory.annotate_scanned(
            found, ram_gb=32, vram_gb=8, overcommit=False)
        assert "sığmaz" in out[0]["reason"]
        out2 = inventory.annotate_scanned(
            found, ram_gb=32, vram_gb=8, overcommit=True)
        assert "sayfalayarak" in out2[0]["reason"]


class TestOllamaServer:
    @pytest.fixture
    def server(self, monkeypatch):
        s = OllamaServer(exe="ollama.exe")
        return s

    def test_status_unreachable(self, server, monkeypatch):
        monkeypatch.setattr(server, "_get", lambda *a, **k: None)
        st = server.status()
        assert st["reachable"] is False
        assert st["models"] == []

    def test_sync_inventory_adds_suggestions(self, server, inventory, monkeypatch):
        monkeypatch.setattr(server, "list_models", lambda: [
            {"name": "ornith-122b:latest", "size": 1000,
             "details": {"family": "qwen35moe", "parameter_size": "124.6B"}},
        ])
        monkeypatch.setattr(server, "status", lambda: {"reachable": True})
        added = server.sync_inventory(inventory)
        assert len(added) == 1
        rec = inventory.get("ornith-122b")
        assert rec.backend == "ollama"
        assert rec.source == "ollama-scan"
        assert rec.enabled is False  # etkinleştirme kullanıcı onayı ister

    def test_sync_idempotent(self, server, inventory, monkeypatch):
        monkeypatch.setattr(server, "list_models", lambda: [
            {"name": "m:latest", "size": 1, "details": {}},
        ])
        server.sync_inventory(inventory)
        assert server.sync_inventory(inventory) == []

    def test_chat_payload_shape(self, server, monkeypatch):
        captured = {}

        def fake_post(path, payload, timeout=600.0):
            captured["path"] = path
            captured["payload"] = payload
            return {"message": {"role": "assistant", "content": "merhaba"}}

        monkeypatch.setattr(server, "_post", fake_post)
        out = server.chat("ornith-122b:latest",
                          [{"role": "user", "content": "selam"}])
        assert out["message"]["content"] == "merhaba"
        assert captured["path"] == "/api/chat"
        assert captured["payload"]["model"] == "ornith-122b:latest"
        assert captured["payload"]["stream"] is False


class TestLlamaCppServer:
    @pytest.fixture
    def server(self, tmp_path):
        # Boş port: gerçek llama-server çalışıyor olabilir
        return LlamaCppServer(binary=str(tmp_path / "fake-server.exe"),
                              port=18099, idle_unload_seconds=0)

    def test_status_no_binary_not_running(self, server):
        st = server.status()
        assert st["running"] is False
        assert st["reachable"] is False

    def test_ensure_model_missing_file(self, server, tmp_path):
        out = server.ensure_model(str(tmp_path / "yok.gguf"))
        assert out["ok"] is False
        assert "bulunamadı" in out["error"] or "yok" in out["error"]

    def test_start_without_binary(self, server, tmp_path):
        f = tmp_path / "m.gguf"
        f.write_bytes(b"GGUF")
        server.binary = None
        out = server.start(str(f))
        assert out["ok"] is False
        assert "bulunamadı" in out["error"]

    def test_loaded_model_none_when_stopped(self, server):
        assert server.loaded_model() is None

    def test_chat_marks_last_used(self, server, monkeypatch):
        monkeypatch.setattr(server, "_last_used", 0.0)
        monkeypatch.setattr(
            "urllib.request.urlopen",
            lambda *a, **k: (_ for _ in ()).throw(OSError("kapali")))
        out = server.chat([{"role": "user", "content": "x"}])
        assert out["ok"] is False
        assert server._last_used > 0

    def test_maybe_unload_when_idle(self, server):
        server._model_path = "x.gguf"
        server._proc = type("P", (), {
            "poll": lambda s: None,
            "terminate": lambda s: None,
            "wait": lambda s, timeout=None: None,
        })()
        server._last_used = 0.0
        server.idle_unload_seconds = 1
        out = server.maybe_unload()
        assert out["ok"] is True
        assert out["unloaded"] is True

    def test_preflight_refuses_when_memory_tight(self, server, tmp_path,
                                                 monkeypatch):
        f = tmp_path / "dev.gguf"
        f.write_bytes(b"GGUF" + b"\x00" * 200)
        monkeypatch.setattr(server, "_free_ram_mb", lambda: 1024)
        monkeypatch.setattr(server, "_free_vram_mb", lambda: 512)
        out = server.start(str(f))
        assert out["ok"] is False
        assert "Bellek yetersiz" in out["error"]
        assert "preflight" in out

    def test_preflight_overcommit_allows_oversized_mmap(
            self, server, tmp_path, monkeypatch):
        """models.allow_overcommit açıkken dosya boyutu resident RAM
        sayılmaz — yalnızca KV + çalışma seti denetlenir (büyük MoE
        mmap senaryosu)."""
        import marjio.server.app as srv
        f = tmp_path / "dev.gguf"
        f.write_bytes(b"GGUF" + b"\x00" * 200)
        monkeypatch.setattr(server, "_free_ram_mb", lambda: 8192)
        monkeypatch.setattr(server, "_free_vram_mb", lambda: 2048)
        # dosya ~100GB — resident olsaydı bütçeyi aşardı
        monkeypatch.setattr(server, "_gguf_size_bytes",
                            lambda p: 100 * 1024 ** 3)
        monkeypatch.setattr(srv.settings, "get",
                            lambda g, k, d=None: (
                                True if (g, k) == ("models",
                                                   "allow_overcommit")
                                else d))
        pre = server._preflight(str(f), ctx_size=1024, n_gpu_layers=None)
        assert pre["ok"] is True
        assert pre["overcommit"] is True

    def test_preflight_passes_with_room(self, server, tmp_path, monkeypatch):
        f = tmp_path / "kucuk.gguf"
        f.write_bytes(b"GGUF" + b"\x00" * 200)
        monkeypatch.setattr(server, "_free_ram_mb", lambda: 60 * 1024)
        monkeypatch.setattr(server, "_free_vram_mb", lambda: 10 * 1024)
        pre = server._preflight(str(f), ctx_size=8192,
                                n_gpu_layers=-1)
        assert pre["ok"] is True
        assert pre["need_mb"] > 0

    def test_preflight_unknown_monitoring_is_permissive(
            self, server, tmp_path, monkeypatch):
        f = tmp_path / "m.gguf"
        f.write_bytes(b"GGUF" + b"\x00" * 200)
        monkeypatch.setattr(server, "_free_ram_mb", lambda: None)
        monkeypatch.setattr(server, "_free_vram_mb", lambda: None)
        pre = server._preflight(str(f), ctx_size=8192, n_gpu_layers=None)
        assert pre["ok"] is True

    def test_gguf_size_sums_shards(self, server, tmp_path):
        (tmp_path / "buyuk-00001-of-00002.gguf").write_bytes(b"a" * 100)
        (tmp_path / "buyuk-00002-of-00002.gguf").write_bytes(b"b" * 50)
        size = server._gguf_size_bytes(
            str(tmp_path / "buyuk-00001-of-00002.gguf"))
        assert size == 150

    def test_sig_mismatch_detects_ctx_change(self, server):
        a = server._sig("C:/m.gguf", 8192, -1, [])
        b = server._sig("C:/m.gguf", 64024, -1, [])
        assert not server._sig_eq(a, b)
        assert server._sig_eq(a, dict(a))
        c = server._sig("C:/diger.gguf", 8192, -1, [])
        assert not server._sig_eq(a, c)

    def test_unmanaged_without_sig_is_restarted_not_adopted(
            self, server, tmp_path, monkeypatch):
        """İmza kaydı olmayan yabancı sunucu sahiplenilmez — argümanlar
        doğrulanamadığı için bizim argümanlarla yeniden başlatılır."""
        f = tmp_path / "m.gguf"
        f.write_bytes(b"GGUF" + b"\x00" * 100)
        calls = {"stop_ext": 0, "start": 0}
        monkeypatch.setattr(server, "loaded_model", lambda: str(f))
        monkeypatch.setattr(server, "status",
                            lambda: {"reachable": True})
        monkeypatch.setattr(server, "_read_sig", lambda: None)
        monkeypatch.setattr(server, "stop_external",
                            lambda: calls.__setitem__(
                                "stop_ext", calls["stop_ext"] + 1)
                            or {"stopped": True})
        monkeypatch.setattr(server, "start",
                            lambda *a, **k: calls.__setitem__(
                                "start", calls["start"] + 1)
                            or {"ok": True})
        out = server.ensure_model(str(f), ctx_size=8192)
        assert calls["stop_ext"] == 1
        assert calls["start"] == 1
        assert out["ok"] is True
        assert "already" not in out

    def test_unmanaged_with_matching_sig_is_adopted(
            self, server, tmp_path, monkeypatch):
        f = tmp_path / "m.gguf"
        f.write_bytes(b"GGUF" + b"\x00" * 100)
        sig = server._sig(str(f), 8192, -1, [])
        monkeypatch.setattr(server, "loaded_model", lambda: str(f))
        monkeypatch.setattr(server, "status",
                            lambda: {"reachable": True})
        monkeypatch.setattr(server, "_read_sig", lambda: sig)
        out = server.ensure_model(str(f), ctx_size=8192, n_gpu_layers=-1)
        assert out["ok"] is True
        assert out.get("already") is True
        assert out.get("managed") is False

    def test_loading_orphan_same_model_blocks_duplicate_spawn(
            self, server, tmp_path, monkeypatch):
        """Yükleme ortasındaki orphan (port 503, _proc=None) ikinci
        kopya başlatılmasına izin vermez — disk ikiye katlanırdı."""
        f = tmp_path / "m.gguf"
        f.write_bytes(b"GGUF" + b"\x00" * 100)
        calls = {"start": 0}
        monkeypatch.setattr(server, "loaded_model", lambda: None)
        monkeypatch.setattr(server, "status",
                            lambda: {"reachable": False,
                                     "running": False})
        monkeypatch.setattr(server, "foreign_llama_servers",
                            lambda: [{"pid": 999, "port": server.port,
                                      "mem_mb": 512,
                                      "cmd": f"llama-server.exe -m {f} "
                                             f"--port {server.port}"}])
        monkeypatch.setattr(server, "start",
                            lambda *a, **k: calls.__setitem__(
                                "start", calls["start"] + 1)
                            or {"ok": True})
        out = server.ensure_model(str(f), ctx_size=8192)
        assert out["ok"] is False
        assert out.get("loading") is True
        assert calls["start"] == 0

    def test_stop_kills_unmanaged_listener(self, server, monkeypatch):
        server._model_path = "C:/x.gguf"
        monkeypatch.setattr(server, "status",
                            lambda: {"reachable": True})
        killed = {"stopped": True}
        monkeypatch.setattr(server, "stop_external",
                            lambda: killed)
        out = server.stop()
        assert out["ok"] is True
        assert out["stopped"] is True
        assert out.get("external") is True

    def test_maybe_unload_memory_pressure(self, server, monkeypatch):
        server._model_path = "x.gguf"
        server._proc = type("P", (), {
            "poll": lambda s: None,
            "terminate": lambda s: None,
            "wait": lambda s, timeout=None: None,
        })()
        server._last_used = time.time() - 130   # >120s ama <idle_unload
        server.idle_unload_seconds = 600
        monkeypatch.setattr(server, "_free_ram_mb", lambda: 1024)
        monkeypatch.setattr(server, "_free_vram_mb", lambda: 8192)
        out = server.maybe_unload()
        assert out["unloaded"] is True
        assert out["reason"] == "memory_pressure"

    def test_maybe_unload_normal_pressure_keeps_model(self, server,
                                                       monkeypatch):
        """RAM 2-6GB arası 'normal baskı' artık boşaltma tetiklemez —
        sadece idle_unload_seconds beklenir."""
        server._model_path = "x.gguf"
        server._proc = type("P", (), {
            "poll": lambda s: None,
            "terminate": lambda s: None,
            "wait": lambda s, timeout=None: None,
        })()
        server._last_used = time.time() - 130
        server.idle_unload_seconds = 600
        monkeypatch.setattr(server, "_free_ram_mb", lambda: 4096)
        monkeypatch.setattr(server, "_free_vram_mb", lambda: 2048)
        out = server.maybe_unload()
        assert out["unloaded"] is False

    def test_maybe_unload_pressure_but_recent_use(self, server,
                                                  monkeypatch):
        server._model_path = "x.gguf"
        server._proc = type("P", (), {
            "poll": lambda s: None,
            "terminate": lambda s: None,
            "wait": lambda s, timeout=None: None,
        })()
        server._last_used = time.time() - 10    # aktif kullanım
        server.idle_unload_seconds = 600
        monkeypatch.setattr(server, "_free_ram_mb", lambda: 2048)
        monkeypatch.setattr(server, "_free_vram_mb", lambda: 8192)
        out = server.maybe_unload()
        assert out["unloaded"] is False


class TestShardScan:
    def test_split_gguf_single_record(self, tmp_path, inventory):
        (tmp_path / "buyuk-model-00001-of-00002.gguf").write_bytes(b"a" * 100)
        (tmp_path / "buyuk-model-00002-of-00002.gguf").write_bytes(b"b" * 50)
        found = inventory.scan_directory(tmp_path)
        assert len(found) == 1
        assert found[0].path.endswith("00001-of-00002.gguf")
        assert found[0].size_bytes == 150  # shard toplamı
