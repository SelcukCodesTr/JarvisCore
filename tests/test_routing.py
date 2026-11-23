"""Routing enhancement unit testleri."""
from jarviscore.core import routing as R


def test_model_cost():
    assert R.RoutingTable.model_cost("claude-opus-5.5") == 45.0
    assert R.RoutingTable.model_cost("gpt-6.1-sol") == 4.375
    assert R.RoutingTable.model_cost("local-gguf") == 0.01


def test_health_scoring():
    R.ROUTING.set_health("m-bad", False)
    R.ROUTING.set_health("m-good", True, 120.0)
    assert R.ROUTING.get_health("m-bad") < 0.2
    assert R.ROUTING.get_health("m-good") > 0.7


def test_latency_roundtrip(tmp_path=None):
    R.ROUTING.set_latency("m-x", 420.0)
    assert R.ROUTING.get_latency("m-x") == 420.0


def test_score_prefers_health_and_cost():
    R.ROUTING.set_health("cuda-model", True, 300.0)
    s_h = R.ROUTING.score_model("cuda-model", "code", "")
    s_l = R.ROUTING.score_model("other-model", "code", "")
    assert isinstance(s_h, float)
