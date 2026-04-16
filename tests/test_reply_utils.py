from reply import has_cyrillic, has_english_sentence, hits_blocklist, tokenize


class TestTokenize:
    def test_drops_stopwords_and_short_tokens(self):
        toks = tokenize("це якщо і but ai для the тест справа")
        assert "тест" in toks
        assert "справа" in toks
        assert "це" not in toks
        assert "і" not in toks
        assert "the" not in toks
        assert "ai" not in toks

    def test_lowercases(self):
        assert "python" in tokenize("Python PYTHON pythOn")

    def test_mixed_scripts(self):
        toks = tokenize("клубок with yarn")
        assert "клубок" in toks
        assert "yarn" in toks

    def test_strips_punctuation(self):
        toks = tokenize("слово, інше: третє!")
        assert toks == {"слово", "інше", "третє"}


class TestHasEnglishSentence:
    def test_three_english_words_in_a_row(self):
        assert has_english_sentence("ось текст and then we go далі")

    def test_two_english_words_not_enough(self):
        assert not has_english_sentence("I am тут")

    def test_all_ukrainian(self):
        assert not has_english_sentence("привіт як справи норм")

    def test_loanwords_broken_by_cyrillic(self):
        assert not has_english_sentence("офк треба навайбкодити фідбек")


class TestHasCyrillic:
    def test_ukrainian(self):
        assert has_cyrillic("привіт")

    def test_empty(self):
        assert not has_cyrillic("")

    def test_english_only(self):
        assert not has_cyrillic("hello world")

    def test_mixed(self):
        assert has_cyrillic("hello світ")


class TestHitsBlocklist:
    def test_ai_phrase(self):
        assert hits_blocklist("As an AI, I cannot") == "as an ai"

    def test_language_model(self):
        assert hits_blocklist("As a language model") == "as a language model"

    def test_ukrainian_refusal(self):
        assert hits_blocklist("я не можу допомогти з цим")

    def test_clean_text(self):
        assert hits_blocklist("норм все") is None

    def test_case_insensitive(self):
        assert hits_blocklist("AS AN AI") == "as an ai"
