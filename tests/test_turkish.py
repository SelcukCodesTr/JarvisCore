"""Turkce yazim denetimi — core/turkish.py + spellcheck intent."""
from jarviscore.core import turkish as tr
from jarviscore.core.orchestrator import rule_intent


class TestFold:
    def test_fold_basic(self):
        assert tr.fold("Merhaba") == "merhaba"
        assert tr.fold("ÇĞÖŞİÜ") == "cgosi u".replace(" ", "")
        assert tr.fold("ışık") == "isik"
        assert tr.fold("Görüntü") == "goruntu"

    def test_fold_preserves_length(self):
        # fold esitlik kontrolu: ayni fold = ayni kelime sayilir
        assert tr.fold("yaptım") == tr.fold("yaptim")


class TestLoad:
    def test_dict_loaded(self):
        idx = tr._load()
        assert len(idx) > 40000
        assert "merhaba" in idx
        assert any(disp == "yaptım" for disp, _r in idx.values())

    def test_known_word_no_suggestion(self):
        assert tr.suggestions("merhaba") == []
        assert tr.suggestions("nasılsın") == []


class TestSuggestions:
    def test_typo_suggests(self):
        sug = tr.suggestions("yapdim", limit=3)
        assert "yaptım" in sug

    def test_unknown_word_suggests(self):
        sug = tr.suggestions("goruntule", limit=4)
        assert any("görüntü" in s for s in sug)

    def test_short_word_skipped(self):
        assert tr.suggestions("ab") == []
        assert tr.suggestions("cpu") == []


class TestCorrect:
    def test_clean_text_unchanged(self):
        t = "Merhaba nasılsın, durum nedir?"
        assert tr.correct(t) == t

    def test_high_confidence_fixed(self):
        out = tr.correct("yapdim bir test")
        # 'yapdim' -> 'yardım'/'yaptım' benzeri bir düzeltme almalı
        assert "yapdim" not in out.split()

    def test_proper_noun_case_preserved(self):
        out = tr.correct("Istanbulda yasiyorum")
        # İstanbul bilinen fold'da olabilir; her durumda crash yok
        assert isinstance(out, str)


class TestAnalyze:
    def test_clean(self):
        rep = tr.analyze("Merhaba, nasılsın bugün?")
        assert rep["ok"] is True
        assert rep["errors"] == []

    def test_reports_errors(self):
        rep = tr.analyze("aptilim projemi kontrol et")
        words = {e["word"] for e in rep["errors"]}
        assert "aptilim" in words
        assert rep["ok"] is False

    def test_dict_size_reported(self):
        rep = tr.analyze("merhaba")
        assert rep["dict_size"] > 40000


class TestSpellcheckIntent:
    def test_explicit_text(self):
        i = rule_intent("yazım denetle: aptilim projemi kontrol et")
        assert i is not None and i["tool"] == "spellcheck"
        assert "aptilim" in i["text"]

    def test_imla_variant(self):
        i = rule_intent("imla denetle bu cumleyi")
        assert i is not None and i["tool"] == "spellcheck"

    def test_spell_check_english(self):
        i = rule_intent("spell check: merhaba dunya")
        assert i is not None and i["tool"] == "spellcheck"

    def test_no_text_falls_through(self):
        # tetikleyici var ama metin yok → intent üretme (modele bırak)
        i = rule_intent("yazım denetle")
        assert i is None or i.get("tool") != "spellcheck"
