"""Tests for finding what players like and don't like from review text."""

from collector import review_words
from collector.review_words import compare_reviews, review_phrases


def test_review_phrases_skips_filler_and_keeps_pairs():
    phrases = review_phrases("The synergies are great, and the deck building is so deep!")
    assert "synergies" in phrases
    assert "deck building" in phrases
    assert "the" not in phrases
    assert "great" not in phrases  # Too common in reviews to say anything.


def test_review_phrases_counts_each_phrase_once():
    assert review_phrases("grind grind grind") == {"grind"}


def test_compare_reviews_finds_each_side():
    positive = [(True, "Amazing synergies and deck building") for _ in range(8)]
    positive += [(True, "Deck building is deep, synergies everywhere") for _ in range(4)]
    negative = [(False, "Too much RNG and grind") for _ in range(5)]
    negative += [(False, "The RNG ruins runs") for _ in range(2)]
    likes, dislikes = compare_reviews(positive + negative)

    assert likes[0].text in {"deck building", "synergies"}
    assert {p.text for p in likes} >= {"synergies", "deck building"}
    assert dislikes[0].text == "rng"
    assert dislikes[0].reviews == 7


def test_phrases_that_repeat_a_picked_phrase_are_skipped():
    reviews = (
        [(True, "Deck building is deep") for _ in range(3)]
        + [(True, "Loved the deck building") for _ in range(3)]
        + [(False, "too long") for _ in range(6)]
    )
    likes, _ = compare_reviews(reviews)
    texts = [p.text for p in likes]
    assert "deck building" in texts
    assert "deck" not in texts and "building" not in texts


def test_rare_phrases_are_ignored():
    reviews = [(True, "synergies")] * 2 + [(False, "rng")] * 2
    assert compare_reviews(reviews) == ([], [])


def test_needs_both_kinds_of_review():
    assert compare_reviews([(True, "synergies synergies")] * 10) == ([], [])
    assert compare_reviews([]) == ([], [])


def test_returns_at_most_the_requested_count():
    words = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf"]
    reviews = [(True, " ".join(words))] * 5 + [(False, "zulu")] * 5
    likes, _ = compare_reviews(reviews, count=3)
    assert len(likes) == 3
    assert review_words.TOP_PHRASES == 5
