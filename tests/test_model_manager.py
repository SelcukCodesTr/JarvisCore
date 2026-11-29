"""Model Yöneticisi plan hesapları + yönlendirme tablosu testleri."""

import pytest

from marjio.core import model_manager as mm
from marjio.core.models import LlamaCppServer
from marjio.core.routing import RoutingTable


def _fake(monkeypatch, *, size_mb=0, kv_mb=0, moe=False, layers=None,
          vram_mb=12000, ram_mb=50000):
    monkeypatch.setattr(
        LlamaCppServer, "_gguf_size_bytes",
        staticmethod(lambda p: size_mb * 1024 * 1024))
    monkeypatch.setattr(
        LlamaCppServer, "_gguf_inspect",
        staticmethod(lambda p, c: {
            "kv_bytes": kv_mb * 1024 * 1024,
            "is_moe": moe, "block_count": layers}))
    monkeypatch.setattr(
        LlamaCppServer, "_free_vram_mb", staticmethod(lambda: vram_mb))
    monkeypatch.setattr(
        LlamaCppServer, "_free_ram_mb", staticmethod(lambda: ram_mb))


class TestPlanModel:
    def test_small_model_full_gpu(self, monkeypatch):
        _fake(monkeypatch, size_mb=5000, kv_mb=2000, layers=32)
        p = mm.plan_model("x.gguf")
        assert p["verdict"] == "tam_gpu" and p["ngl"] == -1

    def test_moe_over_vram_goes_cpu_moe(self, monkeypatch):
        _fake(monkeypatch, size_mb=18000, kv_mb=3000, moe=True,
              layers=48)
        p = mm.plan_model("x.gguf")
        assert p["verdict"] == "cpu_moe" and p["cpu_moe"] is True
        assert p["ngl"] == -1

    def test_dense_partial_gpu(self, monkeypatch):
        # 20GB dense, 40 katman, 2GB KV, 12GB VRAM → ~18 katman GPU
        _fake(monkeypatch, size_mb=20480, kv_mb=2000, moe=False,
              layers=40, vram_mb=12000)
        p = mm.plan_model("x.gguf")
        assert p["verdict"] == "kismi_gpu"
        assert 0 < p["ngl"] < 40

    def test_huge_model_cpu(self, monkeypatch):
        _fake(monkeypatch, size_mb=200000, kv_mb=5000, moe=False,
              layers=4, vram_mb=12000)
        p = mm.plan_model("x.gguf")
        assert p["verdict"] == "cpu" and p["ngl"] == 0

    def test_missing_file_unknown(self, monkeypatch, tmp_path):
        _fake(monkeypatch, size_mb=0)
        p = mm.plan_model(str(tmp_path / "yok.gguf"))
        assert p["verdict"] == "bilinmiyor"

    def test_no_layers_ratio_fallback(self, monkeypatch):
        _fake(monkeypatch, size_mb=5000, kv_mb=1000, layers=None)
        p = mm.plan_model("x.gguf")
        assert p["verdict"] == "tam_gpu"


class TestRoutingTable:
    def test_set_get_roundtrip(self, tmp_path):
        rt = RoutingTable(tmp_path / "r.json")
        assert rt.set("code", "qwen3-coder-30b")
        assert rt.get()["code"] == "qwen3-coder-30b"
        # silme
        rt.set("code", "")
        assert rt.get()["code"] == ""

    def test_invalid_category(self, tmp_path):
        rt = RoutingTable(tmp_path / "r.json")
        assert not rt.set("hack", "x")

    def test_all_categories_present(self, tmp_path):
        rt = RoutingTable(tmp_path / "r.json")
        g = rt.get()
        assert set(g) == {"code", "deep", "vision", "light", "default"}
        assert all(v == "" for v in g.values())

    def test_persistence(self, tmp_path):
        p = tmp_path / "r.json"
        RoutingTable(p).set("deep", "ornith-122b")
        assert RoutingTable(p).get()["deep"] == "ornith-122b"


class TestBenchMemory:
    def _rt(self, monkeypatch, tmp_path):
        import marjio.core.routing as R
        monkeypatch.setattr(R, "BENCH_FILE", tmp_path / "b.json")
        monkeypatch.setattr(R, "HEALTH_FILE", tmp_path / "h.json")
        monkeypatch.setattr(R, "LATENCY_FILE", tmp_path / "l.json")
        monkeypatch.setattr(R, "PROFILE_FILE", tmp_path / "p.json")
        monkeypatch.setattr(R, "_bench_cache", {"t": 0.0, "data": {}})
        return RoutingTable(tmp_path / "r.json")

    def test_set_get_bench(self, monkeypatch, tmp_path):
        rt = self._rt(monkeypatch, tmp_path)
        rt.set_bench("m1", 55.5)
        assert rt.bench_tok_s("m1") == 55.5
        assert rt.bench_all()["m1"] == 55.5
        assert rt.bench_tok_s("yok") is None
        rt.set_bench("m1", None)      # tok_s yoksa yazmaz
        assert rt.bench_tok_s("m1") == 55.5

    def test_stale_bench_ignored(self, monkeypatch, tmp_path):
        import time as _t
        rt = self._rt(monkeypatch, tmp_path)
        rt.set_bench("m1", 50.0, ts=_t.time() - 40 * 86400)
        assert rt.bench_tok_s("m1") is None

    def test_score_speed_bonus(self, monkeypatch, tmp_path):
        rt = self._rt(monkeypatch, tmp_path)
        rt.set_bench("fast", 80)
        rt.set_bench("slow", 10)
        sf = rt.score_model("fast", "light")
        ss = rt.score_model("slow", "light")
        assert sf > ss


class TestHealthTrend:
    def test_trend_aggregates(self, monkeypatch, tmp_path):
        import marjio.core.routing as R
        monkeypatch.setattr(R, "HEALTH_FILE", tmp_path / "h.json")
        monkeypatch.setattr(R, "HEALTH_HIST_FILE",
                            tmp_path / "hh.jsonl")
        rt = RoutingTable(tmp_path / "r.json")
        rt.set_health("m1", True, 100)
        rt.set_health("m1", False, 300)
        rt.set_health("m2", True, 200)
        items = {i["model"]: i for i in R.health_trend(7)}
        assert items["m1"]["n"] == 2 and items["m1"]["ok_rate"] == 0.5
        assert items["m1"]["avg_lat_ms"] == 200
        assert items["m2"]["ok_rate"] == 1.0

    def test_hist_prunes(self, monkeypatch, tmp_path):
        import marjio.core.routing as R
        f = tmp_path / "hh.jsonl"
        monkeypatch.setattr(R, "HEALTH_HIST_FILE", f)
        # ~400KB üstü dosya → yarıya budanır
        row = '{"ts":1,"model":"xxxx","healthy":true,' \
              '"latency_ms":12345}\n'
        f.write_text(row * 9000, encoding="utf-8")   # ~540KB
        R._hist_append({"ts": 2, "model": "x", "healthy": True})
        lines = f.read_text(encoding="utf-8").splitlines()
        assert len(lines) <= 2001


class TestManagerReportBench:
    def test_bench_field(self, monkeypatch, tmp_path):
        from marjio.core.models import ModelRecord
        _fake(monkeypatch, size_mb=5000, kv_mb=2000, layers=32)
        f = tmp_path / "m.gguf"
        f.write_bytes(b"x")
        rec = ModelRecord(id="m1", name="M1", path=str(f),
                          enabled=True)
        rep = mm.manager_report([rec], bench={"m1": 42.0})
        assert rep["items"][0]["bench_tok_s"] == 42.0
        rep2 = mm.manager_report([rec])
        assert rep2["items"][0]["bench_tok_s"] is None
