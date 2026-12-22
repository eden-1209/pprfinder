from paperfinder import text


def test_no_bigrams_across_stopwords():
    grams = text.ngrams("loss of bone density")
    assert "bone density" in grams and "loss bone" not in grams


def test_clean_strips_jats():
    assert text.clean("<jats:p>A &amp; B</jats:p>") == "A & B"


def test_norm_doi_and_title():
    assert text.norm_doi("https://doi.org/10.1000/ABC") == "10.1000/abc"
    assert text.norm_doi("n/a") is None
    assert text.norm_title("Bone-Loss: A Study!") == "bone loss a study"


def test_stem():
    assert [text.stem(w) for w in ("studies", "bones", "loss", "analysis")] == \
        ["study", "bone", "loss", "analysis"]
