"""WebSearchEngine unit testleri (network yok — provider-den altyapı)."""
from jarviscore.core import websearch as W


def test_provider_list_has_builtin():
    assert any(p["id"] == "duckduckgo" for p in W.WebSearchEngine.provider_list())


def test_providers_when_no_keys():
    # TAVILY_API_KEY/EXA_API_KEY env bozulursa duckduckgo bile hayali olur
    for p in W.WebSearchEngine.provider_list():
        assert isinstance(p["env"], str)
    # env keys: lang yoksa provider doğal olarak filter edilir
    assert "duckduckgo" in W.WebSearchEngine.providers()


def test_search_no_results_when_dead():
    e = W.WebSearchEngine()
    e.providers = lambda: []      # sahte provider seti — network-den
    assert e.search("anything", limit=3) == []
    assert e.search("") == []


def test_fetch_url_dead():
    e = W.WebSearchEngine()
    out = e.fetch_url("http://127.0.0.1:1/nope", timeout=1)
    assert isinstance(out.get("error"), str)


def test_search_result_shape():
    r = W.SearchResult(title="t", url="u", snippet="s", provider="x")
    d = r.to_dict()
    assert d["title"] == "t" and d["url"] == "u"
