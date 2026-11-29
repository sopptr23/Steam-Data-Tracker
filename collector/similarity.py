"""Finds games that are similar to a group's seed games, based on their Steam user tags.

How it works:

1. Get the top tags (with weights) for each seed game, and average them into one "tag profile"
   for the group. Tags that most of the seeds share end up the strongest.
2. Search the store for games with the profile's strongest tags. Generic tags like
   "Singleplayer" or "Pixel Graphics" are skipped for searching, since almost every game has
   them.
3. Score every game we found by how close its tags are to the profile (cosine similarity, shown
   as 0 to 100%), and keep the best ones. Generic tags count for less here, so games don't
   look alike just because they're both "Singleplayer".

Typical usage example:

  settings = GroupSettings(seed_app_ids=(646570, 2379780))
  preview = build_preview(SteamClient(HttpClient()), settings, tag_names)
  for match in preview.matches[:5]:
      print(match.name, match.similarity_pct)
"""

from __future__ import annotations

import itertools
import logging
import math
from collections.abc import Iterable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from collector.steam import ReviewSummary, SteamClient, StoreItem

logger = logging.getLogger(__name__)

MIN_SEEDS = 2
MAX_SEEDS = 10
DEFAULT_MAX_GAMES = 100
MAX_GAMES_LIMIT = 500  # Same limit as the segments.max_games check in the database.
MIN_REVIEWS = 10  # Games with fewer reviews than this are left out, since they're mostly noise.
SEARCH_TAG_COUNT = 3  # How many of the profile's top tags to search with.
PAGES_PER_TAG = 4  # Store result pages to read when searching one tag (about 25 games each).
PAGES_PER_TAG_PAIR = 2  # Store result pages to read when searching two tags together.
SEARCH_PAGE_SIZE = 25
SHARED_TAGS_SHOWN = 5
GENERIC_TAG_WEIGHT = 0.2  # Generic tags count for a fifth of their weight when scoring.

# Tags almost every game has. They aren't used for searching, since that would bring back a
# pile of unrelated games, and they count for less when scoring.
GENERIC_TAG_NAMES = frozenset(
    {
        "Singleplayer",
        "Multiplayer",
        "Co-op",
        "Online Co-Op",
        "Indie",
        "Casual",
        "2D",
        "3D",
        "Pixel Graphics",
        "Great Soundtrack",
        "Atmospheric",
        "Colorful",
        "Cute",
        "Funny",
        "Stylized",
        "Cartoony",
        "Hand-drawn",
        "Family Friendly",
        "Early Access",
        "Free to Play",
        "Difficult",
        "Replay Value",
    }
)


@dataclass(frozen=True)
class GroupSettings:
    """What defines a group: its seed games and its optional tag rules.

    Attributes:
        seed_app_ids: The 2 to 10 games picked to define the group.
        required_tag_ids: A game needs all of these tags to be in the group.
        excluded_tag_ids: A game with any of these tags is left out. This only checks a game's
            top 20 tags, since that's all Steam gives us.
        max_games: The most games the group can have, counting the seeds.
    """

    seed_app_ids: tuple[int, ...]
    required_tag_ids: tuple[int, ...] = ()
    excluded_tag_ids: tuple[int, ...] = ()
    max_games: int = DEFAULT_MAX_GAMES

    def __post_init__(self) -> None:
        """Checks that the settings make sense.

        Raises:
            ValueError: If there are too few or too many seeds, a seed is listed twice,
                max_games is out of range, or a tag is both required and excluded.
        """
        if len(set(self.seed_app_ids)) != len(self.seed_app_ids):
            raise ValueError("Each seed game can only be picked once.")
        if not MIN_SEEDS <= len(self.seed_app_ids) <= MAX_SEEDS:
            raise ValueError(f"Pick between {MIN_SEEDS} and {MAX_SEEDS} seed games.")
        if not 1 <= self.max_games <= MAX_GAMES_LIMIT:
            raise ValueError(f"Max games has to be between 1 and {MAX_GAMES_LIMIT}.")
        if set(self.required_tag_ids) & set(self.excluded_tag_ids):
            raise ValueError("A tag can't be both required and excluded.")


@dataclass(frozen=True)
class Match:
    """One game in a group, with how similar it is to the seeds.

    Attributes:
        app_id: Steam app ID.
        name: Name on the store.
        similarity_pct: How close its tags are to the group's tag profile, from 0 to 100. For a
            seed, this is compared to the other seeds only.
        is_seed: True if it's one of the games picked to define the group.
        shared_tag_ids: Up to 5 of the group's top tags that this game also has, strongest
            first.
        tag_weights: The game's own tags and weights, strongest first.
        reviews: The game's review score, if it has one.
    """

    app_id: int
    name: str
    similarity_pct: float
    is_seed: bool
    shared_tag_ids: tuple[int, ...]
    tag_weights: dict[int, int]
    reviews: ReviewSummary | None


@dataclass(frozen=True)
class GroupPreview:
    """What the group would look like with the current settings.

    Attributes:
        settings: The settings the preview was made with.
        profile: The group's tag profile: tag ID to strength (0 to 1), strongest first.
        search_tag_ids: The tags the store search used to find candidates.
        matches: Seeds first, then the most similar games, up to ``settings.max_games``.
        candidates_checked: How many games were scored.
    """

    settings: GroupSettings
    profile: dict[int, float]
    search_tag_ids: tuple[int, ...]
    matches: list[Match]
    candidates_checked: int


def normalize(weights: Mapping[int, int]) -> dict[int, float]:
    """Scales a game's tag weights so its strongest tag is 1.0.

    This way a hugely popular game with thousands of tag votes counts the same as a small one.

    Args:
        weights: Tag ID to weight.

    Returns:
        Tag ID to scaled weight, from 0 to 1. Empty if there are no positive weights.
    """
    top = max(weights.values(), default=0)
    if top <= 0:
        return {}
    return {tag: weight / top for tag, weight in weights.items()}


def tag_profile(seed_weights: Iterable[Mapping[int, int]]) -> dict[int, float]:
    """Averages the seed games' scaled tag weights into one profile for the group.

    A tag only one seed has gets a lower score than a tag every seed has.

    Args:
        seed_weights: Each seed's tag weights.

    Returns:
        Tag ID to strength (0 to 1), strongest first.
    """
    scaled = [normalize(weights) for weights in seed_weights]
    if not scaled:
        return {}
    totals: dict[int, float] = {}
    for weights in scaled:
        for tag, value in weights.items():
            totals[tag] = totals.get(tag, 0.0) + value
    averaged = {tag: total / len(scaled) for tag, total in totals.items()}
    return dict(sorted(averaged.items(), key=lambda pair: (-pair[1], pair[0])))


def cosine_similarity(a: Mapping[int, float], b: Mapping[int, float]) -> float:
    """Measures how alike two sets of tag weights are.

    Args:
        a: Tag ID to weight.
        b: Tag ID to weight.

    Returns:
        A number from 0 (no tags in common) to 1 (same tags in the same proportions).
    """
    dot = sum(value * b[tag] for tag, value in a.items() if tag in b)
    size_a = math.sqrt(sum(value * value for value in a.values()))
    size_b = math.sqrt(sum(value * value for value in b.values()))
    if not size_a or not size_b:
        return 0.0
    return dot / (size_a * size_b)


def downweight(weights: Mapping[int, float], generic_tag_ids: AbstractSet[int]) -> dict[int, float]:
    """Shrinks the weight of generic tags so they can't drive the score.

    Without this, two unrelated games would look similar just because they're both
    "Singleplayer" and "Indie".

    Args:
        weights: Tag ID to weight.
        generic_tag_ids: Tags to shrink.

    Returns:
        The weights, with generic tags multiplied by GENERIC_TAG_WEIGHT.
    """
    return {
        tag: value * GENERIC_TAG_WEIGHT if tag in generic_tag_ids else value
        for tag, value in weights.items()
    }


def similarity_pct(
    profile: Mapping[int, float],
    weights: Mapping[int, int],
    generic_tag_ids: AbstractSet[int] = frozenset(),
) -> float:
    """Scores how close a game's tags are to a group's profile.

    Args:
        profile: The group's tag profile.
        weights: The game's tag weights.
        generic_tag_ids: Tags that count for less, like "Singleplayer".

    Returns:
        The score from 0 to 100, rounded to one decimal place.
    """
    group = downweight(profile, generic_tag_ids)
    game = downweight(normalize(weights), generic_tag_ids)
    return round(100 * cosine_similarity(group, game), 1)


def shared_tags(
    profile: Mapping[int, float],
    weights: Mapping[int, int],
    generic_tag_ids: AbstractSet[int] = frozenset(),
) -> tuple[int, ...]:
    """Lists the group's strongest tags that a game also has, leaving out generic ones.

    Args:
        profile: The group's tag profile, strongest first.
        weights: The game's tag weights.
        generic_tag_ids: Tags to leave out, since they don't say much.

    Returns:
        Up to SHARED_TAGS_SHOWN tag IDs, in profile order.
    """
    shared = (tag for tag in profile if tag in weights and tag not in generic_tag_ids)
    return tuple(shared)[:SHARED_TAGS_SHOWN]


def choose_search_tags(
    profile: Mapping[int, float], skip_tag_ids: Iterable[int], count: int = SEARCH_TAG_COUNT
) -> tuple[int, ...]:
    """Picks the profile's strongest tags to search the store with.

    Args:
        profile: The group's tag profile, strongest first.
        skip_tag_ids: Tags not to search with, like generic, required, or excluded tags.
        count: How many tags to pick.

    Returns:
        Up to ``count`` tag IDs, strongest first.
    """
    skip = set(skip_tag_ids)
    return tuple(tag for tag in profile if tag not in skip)[:count]


def search_queries(
    search_tag_ids: tuple[int, ...], required_tag_ids: tuple[int, ...]
) -> list[tuple[tuple[int, ...], int]]:
    """Plans the store searches used to find candidate games.

    Each search tag gets searched on its own, and each pair of search tags gets searched
    together. Pairs find games closer to the group, and single tags catch the ones pairs miss.
    The required tags get added to every search, so every candidate already has them.

    Args:
        search_tag_ids: Tags picked by choose_search_tags().
        required_tag_ids: Tags every game in the group must have.

    Returns:
        A list of (tag IDs to search, number of pages to read) pairs.
    """
    queries = [((tag, *required_tag_ids), PAGES_PER_TAG) for tag in search_tag_ids]
    queries += [
        ((*pair, *required_tag_ids), PAGES_PER_TAG_PAIR)
        for pair in itertools.combinations(search_tag_ids, 2)
    ]
    if not search_tag_ids and required_tag_ids:
        queries.append((tuple(required_tag_ids), PAGES_PER_TAG))
    return queries


def find_candidates(steam: SteamClient, queries: list[tuple[tuple[int, ...], int]]) -> list[int]:
    """Runs the store searches and collects the app IDs they find.

    Args:
        steam: The Steam client.
        queries: Searches from search_queries().

    Returns:
        App IDs with no repeats, in the order they were found.

    Raises:
        HttpError: If a search failed.
    """
    found: dict[int, None] = {}
    for tag_ids, pages in queries:
        for page in range(pages):
            result = steam.search_by_tags(tag_ids, start=page * SEARCH_PAGE_SIZE)
            found.update(dict.fromkeys(result.app_ids))
            if (page + 1) * SEARCH_PAGE_SIZE >= result.total_count:
                break
    return list(found)


def _seed_matches(
    profile: dict[int, float], seeds: dict[int, StoreItem], generic: AbstractSet[int]
) -> list[Match]:
    """Scores each seed against the profile of the other seeds.

    Scoring a seed against a profile it helped make would always look too good, so each one is
    compared to the others only.

    Args:
        profile: The group's tag profile, used for the shared tags list.
        seeds: App ID to StoreItem for every seed.
        generic: Tags that count for less.

    Returns:
        One Match per seed, in the order the seeds were given.
    """
    matches = []
    for app_id, item in seeds.items():
        others = tag_profile(s.tag_weights for other, s in seeds.items() if other != app_id)
        matches.append(
            Match(
                app_id=app_id,
                name=item.name,
                similarity_pct=similarity_pct(others, item.tag_weights, generic),
                is_seed=True,
                shared_tag_ids=shared_tags(profile, item.tag_weights, generic),
                tag_weights=item.tag_weights,
                reviews=item.reviews,
            )
        )
    return matches


def _keep_candidate(item: StoreItem, excluded: set[int], min_reviews: int) -> bool:
    """Decides if a candidate game is allowed in the group at all.

    Args:
        item: The candidate.
        excluded: Tags that keep a game out.
        min_reviews: The fewest reviews a game needs.

    Returns:
        True if it's a full game with enough reviews and none of the excluded tags.
    """
    has_reviews = item.reviews is not None and item.reviews.review_count >= min_reviews
    return item.is_game and has_reviews and not excluded & item.tag_weights.keys()


def rank_matches(
    profile: dict[int, float],
    seeds: dict[int, StoreItem],
    candidates: Iterable[StoreItem],
    settings: GroupSettings,
    generic_tag_ids: AbstractSet[int] = frozenset(),
    min_reviews: int = MIN_REVIEWS,
) -> list[Match]:
    """Scores the candidates and builds the group's game list.

    Args:
        profile: The group's tag profile.
        seeds: App ID to StoreItem for every seed.
        candidates: Games found by the store searches. Seeds in here are ignored.
        settings: The group's settings.
        generic_tag_ids: Tags that count for less, like "Singleplayer".
        min_reviews: The fewest reviews a candidate needs.

    Returns:
        The seeds first, then the most similar candidates (ties go to the game with more
        reviews), up to ``settings.max_games`` games in total.
    """
    excluded = set(settings.excluded_tag_ids)
    scored = [
        Match(
            app_id=item.app_id,
            name=item.name,
            similarity_pct=similarity_pct(profile, item.tag_weights, generic_tag_ids),
            is_seed=False,
            shared_tag_ids=shared_tags(profile, item.tag_weights, generic_tag_ids),
            tag_weights=item.tag_weights,
            reviews=item.reviews,
        )
        for item in candidates
        if item.app_id not in seeds and _keep_candidate(item, excluded, min_reviews)
    ]
    scored.sort(key=lambda m: (-m.similarity_pct, -(m.reviews.review_count if m.reviews else 0)))
    seed_matches = _seed_matches(profile, seeds, generic_tag_ids)
    room = max(settings.max_games - len(seed_matches), 0)
    return seed_matches + scored[:room]


def _load_seeds(steam: SteamClient, settings: GroupSettings) -> dict[int, StoreItem]:
    """Gets the tags and ratings for the seed games.

    Args:
        steam: The Steam client.
        settings: The group's settings.

    Returns:
        App ID to StoreItem for every seed, in the order they were picked.

    Raises:
        ValueError: If Steam has no tag data for some of the seeds.
        HttpError: If a request failed.
    """
    items = steam.get_store_items(settings.seed_app_ids)
    missing = [app_id for app_id in settings.seed_app_ids if not items.get(app_id, None)]
    no_tags = [app_id for app_id, item in items.items() if not item.tag_weights]
    if missing or no_tags:
        raise ValueError(
            f"Steam has no tag data for these seed games: {sorted(missing + no_tags)}. "
            "Pick different ones."
        )
    return {app_id: items[app_id] for app_id in settings.seed_app_ids}


def build_preview(
    steam: SteamClient, settings: GroupSettings, tag_names: Mapping[int, str]
) -> GroupPreview:
    """Finds the games that would be in a group with these settings.

    This only reads from Steam. Nothing gets saved. It makes about 25 requests, so it takes
    around half a minute because of the rate limits.

    Args:
        steam: The Steam client.
        settings: The group's settings.
        tag_names: Tag ID to name, used to find the generic tags (skipped when searching and
            counted for less when scoring).

    Returns:
        The preview.

    Raises:
        ValueError: If Steam has no tag data for some of the seeds.
        HttpError: If a request failed.
    """
    seeds = _load_seeds(steam, settings)
    profile = tag_profile(item.tag_weights for item in seeds.values())
    generic = {tag for tag, name in tag_names.items() if name in GENERIC_TAG_NAMES}
    skip = generic | set(settings.required_tag_ids) | set(settings.excluded_tag_ids)
    search_tag_ids = choose_search_tags(profile, skip)
    candidate_ids = find_candidates(
        steam, search_queries(search_tag_ids, settings.required_tag_ids)
    )
    new_ids = [app_id for app_id in candidate_ids if app_id not in seeds]
    candidates = steam.get_store_items(new_ids).values()
    logger.info("Scored %d candidate games for %d seeds", len(new_ids), len(seeds))
    return GroupPreview(
        settings=settings,
        profile=profile,
        search_tag_ids=search_tag_ids,
        matches=rank_matches(profile, seeds, candidates, settings, generic),
        candidates_checked=len(new_ids),
    )
