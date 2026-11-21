"""Model Yöneticisi plan hesapları + yönlendirme tablosu testleri."""

import pytest

from jarviscore.core import model_manager as mm
from jarviscore.core.models import LlamaCppServer
from jarviscore.core.routing import RoutingTable


def _fake(monkeypatch, *, size_mb=0, kv_mb=0, moe=False, layers=None,
          vram_mb=12000, ram_mb=50000):
    monkeypatch.setattr(
        LlamaCppServer, "_gguf_size_bytes",
        staticmethod(lambda p: size_mb * 1024 * 1024))
    monkeypatch.setattr(
        LlamaCppServer, "_gguf_kv_bytes",
        staticmethod(lambda p, c: kv_mb * 1024 * 1024))
    monkeypatch.setattr(
        LlamaCppServer, "_gguf_is_moe",
        staticmethod(lambda p: moe))
    monkeypatch.setattr(mm, "_block_count", lambda p: layers)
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
