"""Finds the words and short phrases that show up more in positive or in negative reviews.

For every word and two-word phrase, we count how many positive reviews and how many negative
reviews mention it. A phrase counts as something players like when it shows up in a much bigger
share of positive reviews than negative ones, and the other way around for dislikes. Common
filler words ("the", "game", "really") are skipped.

Typical usage example:

  likes, dislikes = compare_reviews([(True, "Great synergies!"), (False, "Too much RNG")])
  for phrase in likes:
      print(phrase.text, phrase.reviews)
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

TOP_PHRASES = 5
MIN_MENTIONS = 3  # A phrase needs at least this many reviews on its side to count.
PAIR_PREFERENCE = 0.8  # See _upgrade().
_WORD = re.compile(r"[a-z][a-z0-9']*")

# Words that don't say anything about what players like. Mostly English filler, plus words
# that show up in nearly every game review.
_STOP_WORDS_TEXT = """
    a about above after again against all also am an and any are aren't as at be because been
    before being below between both but by can can't cannot could couldn't did didn't do does
    doesn't doing don't down during each even ever every few for from further get gets getting got
    had hadn't has hasn't have haven't having he her here hers herself him himself his how i i'd
    i'll i'm i've if in into is isn't it it's its itself just let's lot lots me more most much
    mustn't my myself no nor not now of off on once one only or other ought our ours ourselves out
    over own pretty quite really same she should shouldn't so some still such than that that's the
    their theirs them themselves then there there's these they they'd they'll they're they've this
    those through thing things think to too under until up very was wasn't way we we'd we'll we're
    we've were weren't what what's when where which while who whom why will with won't would
    wouldn't you you'd you'll you're you've your yours yourself yourselves
    game games play played playing plays player players hour hours hrs steam review reviews
    recommend recommended like liked likes love loved good great bad best better worst fun
    make makes made feel feels felt know want see time times buy bought worth amazing awesome
"""
STOP_WORDS = frozenset(_STOP_WORDS_TEXT.split())


@dataclass(frozen=True)
class Phrase:
    """A word or phrase that stands out in one kind of review.

    Attributes:
        text: The word or phrase, in lowercase.
        reviews: How many reviews on its side mention it.
    """

    text: str
    reviews: int


def review_phrases(text: str) -> set[str]:
    """Gets the words and two-word phrases in a review worth comparing.

    Args:
        text: The review text.

    Returns:
        The words that aren't filler, plus each pair of neighboring words where neither is
        filler. Each one is counted once per review, however many times it appears.
    """
    words = _WORD.findall(text.lower())
    kept = {w for w in words if w not in STOP_WORDS and len(w) > 2}
    pairs = {
        f"{a} {b}"
        for a, b in zip(words, words[1:], strict=False)
        if a in kept and b in kept and a != b
    }
    return kept | pairs


def _count(texts: Iterable[str]) -> tuple[Counter[str], int]:
    """Counts how many of the given reviews mention each phrase.

    Args:
        texts: Review texts.

    Returns:
        A (phrase to review count, number of reviews) pair.
    """
    counts: Counter[str] = Counter()
    total = 0
    for text in texts:
        counts.update(review_phrases(text))
        total += 1
    return counts, total


def _score(mine: int, my_total: int, theirs: int, their_total: int) -> float:
    """Scores how much more a phrase belongs to one side than the other.

    Both shares get a small head start (add-one smoothing), so a phrase that never shows up on
    the other side doesn't score infinitely high.

    Args:
        mine: Reviews on this side that mention the phrase.
        my_total: Reviews on this side.
        theirs: Reviews on the other side that mention it.
        their_total: Reviews on the other side.

    Returns:
        A score. Bigger means more typical of this side. Zero or less means it isn't.
    """
    my_share = (mine + 1) / (my_total + 2)
    their_share = (theirs + 1) / (their_total + 2)
    return my_share * math.log(my_share / their_share)


def _upgrade(picked: list[tuple[float, Phrase]], score: float, phrase: Phrase) -> bool:
    """Swaps a picked single word for a two-word phrase that contains it, if it scores well.

    "deck building" says more than "deck", so it takes the word's place when it scores at
    least PAIR_PREFERENCE times as well.

    Args:
        picked: (score, phrase) pairs picked so far. Changed in place.
        score: The candidate's score.
        phrase: The candidate.

    Returns:
        True if the candidate overlaps a picked phrase (whether or not it replaced it), so it
        shouldn't be added as a new one.
    """
    words = set(phrase.text.split())
    for i, (old_score, old) in enumerate(picked):
        old_words = set(old.text.split())
        if not words & old_words:
            continue
        if (
            len(words) > len(old_words)
            and old_words <= words
            and score >= PAIR_PREFERENCE * old_score
        ):
            picked[i] = (old_score, phrase)
        return True
    return False


def _pick(scored: list[tuple[float, str, int]], count: int) -> list[Phrase]:
    """Takes the best phrases, without repeating words that are already covered.

    Args:
        scored: (score, phrase, review count) for each candidate.
        count: How many phrases to keep.

    Returns:
        Up to ``count`` phrases, best first.
    """
    picked: list[tuple[float, Phrase]] = []
    ranked = sorted(scored, key=lambda item: (-item[0], -len(item[1].split()), item[1]))
    for score, text, reviews in ranked:
        if score <= 0:
            break
        phrase = Phrase(text, reviews)
        if not _upgrade(picked, score, phrase) and len(picked) < count:
            picked.append((score, phrase))
    return [phrase for _, phrase in picked]


def _side(
    mine: Counter[str], my_total: int, theirs: Counter[str], their_total: int, count: int
) -> list[Phrase]:
    """Finds the phrases most typical of one side.

    Args:
        mine: Phrase counts for this side.
        my_total: Reviews on this side.
        theirs: Phrase counts for the other side.
        their_total: Reviews on the other side.
        count: How many phrases to return.

    Returns:
        Up to ``count`` phrases, best first.
    """
    scored = [
        (_score(n, my_total, theirs.get(text, 0), their_total), text, n)
        for text, n in mine.items()
        if n >= MIN_MENTIONS
    ]
    return _pick(scored, count)


def compare_reviews(
    reviews: Iterable[tuple[bool, str]], count: int = TOP_PHRASES
) -> tuple[list[Phrase], list[Phrase]]:
    """Finds what players like and don't like, based on review text.

    Args:
        reviews: (recommended, text) pairs.
        count: How many phrases to return for each side.

    Returns:
        A (likes, dislikes) pair. Each is a list of up to ``count`` phrases, best first. A side
        is empty if there aren't any reviews for it.
    """
    reviews = list(reviews)
    positive, n_positive = _count(text for liked, text in reviews if liked)
    negative, n_negative = _count(text for liked, text in reviews if not liked)
    if not n_positive or not n_negative:
        return [], []
    likes = _side(positive, n_positive, negative, n_negative, count)
    dislikes = _side(negative, n_negative, positive, n_positive, count)
    return likes, dislikes
