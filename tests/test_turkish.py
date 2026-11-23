"""Turkish doğrulayıcı unit testleri."""
from jarviscore.core import turkish as t


def test_known_words_pass_through():
    assert t.correct("kod") == "kod"
    assert t.correct("sistem") == "sistem"


def test_suggestions_present():
    assert "yaptim" in t.suggestions("yaptim".replace("t", "t")) or t.suggestions("aptil")


def test_no_suggestions_for_dict_words():
    assert t.suggestions("kod") == []


def test_analyze_flags_errors():
    out = t.analyze("kodla yaptim aptil")
    assert out["errors"]
    assert all("suggestions" in e for e in out["errors"])
