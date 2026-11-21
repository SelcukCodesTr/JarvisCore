"""Telemetri snapshot testleri — tüm kaynaklar mock'lu."""

from jarviscore.core import telemetry


def test_snapshot_shape(monkeypatch):
    monkeypatch.setattr(telemetry, "_ram",
                        lambda: {"total_gb": 64.0, "free_gb": 40.0,
                                 "used_pct": 37.5})
    monkeypatch.setattr(telemetry, "_gpu",
                        lambda: {"vram_used_mb": 4000,
                                 "vram_total_mb": 12288,
                                 "vram_used_pct": 32.5,
                                 "gpu_util_pct": 10.0,
                                 "gpu_temp_c": 55})
    monkeypatch.setattr(telemetry, "_llm_counters",
                        lambda url: {"prompt": 100.0,
                                     "predicted": 50.0})
    telemetry._last_metrics.update({"ts": 0.0, "prompt": 0.0,
                                    "predicted": 0.0})
    s = telemetry.snapshot("http://x", {"reachable": True})
    assert s["ram"]["free_gb"] == 40.0
    assert s["gpu"]["gpu_temp_c"] == 55
    assert s["llm"]["reachable"] is True
    assert s["tokens"]["prompt_total"] == 100.0


def test_token_rate_between_polls(monkeypatch):
    import time
    monkeypatch.setattr(telemetry, "_llm_counters",
                        lambda url: {"prompt": 200.0,
                                     "predicted": 150.0})
    telemetry._last_metrics.update({"ts": time.time() - 10,
                                    "prompt": 100.0,
                                    "predicted": 50.0})
    s = telemetry.snapshot("http://x", {})
    # delta: prompt +100, predicted +100, dt≈10sn → ~10/s
    assert s["tokens"]["predicted_total"] == 150.0
    assert s["tokens"]["gen_tps"] is not None


def test_no_llm_url_gives_no_tokens(monkeypatch):
    monkeypatch.setattr(telemetry, "_ram", lambda: {})
    monkeypatch.setattr(telemetry, "_gpu", lambda: {})
    s = telemetry.snapshot(None, None)
    assert "tokens" not in s
    assert "llm" not in s
