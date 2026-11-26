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


def test_starter_dict_words_are_loaded():
    """data/turkish_dict.json gerçekten sözlüğe karışıyor (Faz 1 düzeltmesi)."""
    idx = t._load()
    for w in ("yontem", "saglikli", "uretkenlik", "mulakat"):
        assert t.fold(w) in idx


def test_starter_only_word_is_known():
    # 'ycrime' yalnızca starter sözlükte var — correct onu değiştirmemeli.
    assert t.correct("ycrime") == "ycrime"
    assert t.suggestions("ycrime") == []


def test_concat_words_split_when_all_parts_known():
    # turkishnlp segmentasyonu: tüm parçalar sözlükteyse ayırır.
    if t._split_or_none("bugünhavaçokgüzel") is None:
        import pytest
        pytest.skip("turkishnlp verisi yok")
    assert t.correct("bugünhavaçokgüzel") == "bugün hava çok güzel"


def test_concat_words_kept_when_part_unknown():
    # Parçalardan biri sözlükte yoksa bitişik yazı korunur.
    assert t.correct("anasayfamıbeğendim") == "anasayfamıbeğendim"
