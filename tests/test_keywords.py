from paperfinder import keywords
from paperfinder.keywords import Role


def test_bigrams_do_not_span_stopwords():
    phrases = keywords.extract_keyphrases("loss of bone density in astronauts")
    assert "bone density" in phrases
    assert "loss bone" not in phrases
    assert "bone density in" not in phrases


def test_intent_not_anchor():
    phrases = ["systematic review", "microgravity", "bone density", "astronaut"]
    flags = keywords.flag_keyphrases(phrases)
    anchors = keywords.select_anchors(flags)
    phrases_selected = [f.phrase for f in anchors]
    assert "systematic review" not in phrases_selected
    review = next(f for f in flags if f.phrase == "systematic review")
    assert review.role is Role.intent and review.weight == 0.0
    assert all(f.phrase != "astronaut" for f in anchors)  # domain weight 0.5 < 0.7


def test_anchors_capped_at_5():
    phrases = [f"rareterm{i} alpha{i}" for i in range(10)]
    flags = keywords.flag_keyphrases(phrases)
    for f in flags:
        f.rarity = 0.5 + 0.05 * int(f.phrase.split()[0][-1])
    anchors = keywords.select_anchors(flags)
    assert len(anchors) == 5
    assert sum(1 for f in flags if f.is_anchor) == 5


def test_all_generic_summary():
    phrases = ["effect", "impact", "study analysis"]
    flags = keywords.flag_keyphrases(phrases)
    anchors = keywords.select_anchors(flags)
    assert anchors == []
    assert all(f.role is Role.generic for f in flags)


def test_role_rules_and_classifier_hook():
    flags = {f.phrase: f for f in keywords.flag_keyphrases(
        ["systematic review", "regression model", "mortality risk", "mouse",
         "effects", "quantum"])}
    assert flags["systematic review"].role is Role.intent
    assert flags["regression model"].role is Role.method
    assert flags["mortality risk"].role is Role.outcome
    assert flags["mouse"].role is Role.domain
    assert flags["effects"].role is Role.generic
    assert flags["quantum"].role is Role.entity

    # optional classifier overrides entity/generic, and failures keep lexical
    out = keywords.flag_keyphrases(["quantum"], role_classifier=lambda p: "generic")
    assert out[0].role is Role.generic
    out = keywords.flag_keyphrases(["quantum"], role_classifier=lambda p: 1 / 0)
    assert out[0].role is Role.entity
    out = keywords.flag_keyphrases(["quantum"], role_classifier=lambda p: None)
    assert out[0].role is Role.entity


def test_rarity_static_and_pool():
    assert keywords.static_rarity("microgravityxyz") == 1.0
    common = keywords.static_rarity("study")
    rare = keywords.static_rarity("microgravityxyz")
    assert rare > common
    pool = ["bone density loss in astronauts"] * 9 + ["unrelated marine biology study"]
    r = keywords.pool_rarity(["bone density loss", "marine"], pool)
    assert r[1] > r[0]  # rarer in the pool (lower df) -> higher normalised IDF
    assert all(0.0 <= x <= 1.0 for x in r)


def test_build_query_frequency_then_order():
    q = keywords.build_query("bone loss and bone density loss in astronauts during bone scans")
    words = q.split()
    assert words[:2] == ["bone", "loss"]
    assert "and" not in words and "in" not in words and "during" not in words
    # original order restored: bone before loss before density
    assert words.index("bone") < words.index("density") < words.index("astronauts")
    assert len(words) <= 8
