"""Tests for finding similar games: tag profiles, scoring, searching, and ranking."""

import pytest

from collector import similarity
from collector.similarity import GroupSettings
from collector.steam import ReviewSummary, SteamClient, StoreItem, TagSearchPage

SLAY_THE_SPIRE = 646570
BALATRO = 2379780
ROGUELIKE_DECKBUILDER = 1091588
CARD_GAME = 1666


def item(app_id, tags, reviews=100, item_type=0, name=None):
    """Makes a StoreItem for tests.

    Args:
        app_id: Steam app ID.
        tags: Tag ID to weight.
        reviews: Review count, or None for no reviews.
        item_type: Steam's app type number. 0 is a full game.
        name: Game name. Defaults to "Game <app_id>".

    Returns:
        The StoreItem.
    """
    summary = ReviewSummary(reviews, 90, "Very Positive") if reviews is not None else None
    return StoreItem(app_id, name or f"Game {app_id}", dict(tags), summary, None, item_type)


class FakeSteam:
    """A fake SteamClient that answers from dicts instead of calling Steam.

    Attributes:
        items: App ID to StoreItem, for get_store_items().
        pages: Tag IDs searched to a list of pages (each a list of app IDs).
        searches: Every (tag IDs, start) search made so far.
    """

    def __init__(self, items, pages=None, total=None):
        """Sets up the fake.

        Args:
            items: App ID to StoreItem.
            pages: Tag IDs to a list of result pages. Searches not listed return nothing.
            total: Total match count to report for every search. Defaults to a big number.
        """
        self.items = items
        self.pages = pages or {}
        self.total = total
        self.searches = []

    def get_store_items(self, app_ids):
        """Returns the known items for the given app IDs.

        Args:
            app_ids: Steam app IDs.

        Returns:
            App ID to StoreItem, for the ones it knows.
        """
        return {a: self.items[a] for a in app_ids if a in self.items}

    def search_by_tags(self, tag_ids, start=0):
        """Returns one saved page of search results.

        Args:
            tag_ids: The tags searched for.
            start: Result offset.

        Returns:
            The TagSearchPage.
        """
        tag_ids = tuple(tag_ids)
        self.searches.append((tag_ids, start))
        pages = self.pages.get(tag_ids, [])
        index = start // similarity.SEARCH_PAGE_SIZE
        app_ids = pages[index] if index < len(pages) else []
        return TagSearchPage(app_ids, self.total if self.total is not None else 10_000)


def test_normalize_scales_strongest_tag_to_one():
    assert similarity.normalize({1: 200, 2: 100}) == {1: 1.0, 2: 0.5}
    assert similarity.normalize({}) == {}
    assert similarity.normalize({1: 0}) == {}


def test_tag_profile_averages_and_sorts():
    profile = similarity.tag_profile([{1: 100, 2: 50}, {1: 10, 3: 10}])
    assert profile == {1: 1.0, 3: 0.5, 2: 0.25}
    assert list(profile) == [1, 3, 2]
    assert similarity.tag_profile([]) == {}


def test_cosine_similarity():
    assert similarity.cosine_similarity({1: 1.0, 2: 0.5}, {1: 2.0, 2: 1.0}) == pytest.approx(1.0)
    assert similarity.cosine_similarity({1: 1.0}, {2: 1.0}) == 0.0
    assert similarity.cosine_similarity({}, {1: 1.0}) == 0.0


def test_similarity_pct_ignores_scale():
    assert similarity.similarity_pct({1: 1.0, 2: 0.5}, {1: 2000, 2: 1000}) == 100.0
    assert similarity.similarity_pct({1: 1.0}, {2: 50}) == 0.0


def test_generic_tags_count_for_less():
    profile = {1: 1.0, 2: 0.5}  # Tag 1 is generic, like "Singleplayer".
    only_generic = {1: 100}
    assert similarity.similarity_pct(profile, only_generic) > 80
    assert similarity.similarity_pct(profile, only_generic, generic_tag_ids={1}) < 50
    assert similarity.downweight({1: 1.0, 2: 1.0}, {1}) == {1: 0.2, 2: 1.0}


def test_shared_tags_leaves_out_generic_tags():
    assert similarity.shared_tags({1: 1.0, 2: 0.5}, {1: 5, 2: 5}, generic_tag_ids={1}) == (2,)


def test_shared_tags_keeps_profile_order_and_limit():
    profile = {tag: 1.0 - tag / 100 for tag in range(1, 10)}
    weights = {9: 1, 1: 1, 5: 1, 2: 1, 7: 1, 3: 1, 50: 1}
    assert similarity.shared_tags(profile, weights) == (1, 2, 3, 5, 7)


def test_choose_search_tags_skips_tags():
    profile = {1: 1.0, 2: 0.9, 3: 0.8, 4: 0.7, 5: 0.6}
    assert similarity.choose_search_tags(profile, skip_tag_ids={2, 4}) == (1, 3, 5)


def test_search_queries_singles_and_pairs_with_required_tags():
    queries = similarity.search_queries((1, 2, 3), (9,))
    assert ((1, 9), similarity.PAGES_PER_TAG) in queries
    assert ((1, 2, 9), similarity.PAGES_PER_TAG_PAIR) in queries
    assert ((2, 3, 9), similarity.PAGES_PER_TAG_PAIR) in queries
    assert len(queries) == 6


def test_search_queries_with_only_required_tags():
    assert similarity.search_queries((), (9, 8)) == [((9, 8), similarity.PAGES_PER_TAG)]
    assert similarity.search_queries((), ()) == []


def test_find_candidates_dedupes_and_stops_at_the_last_page():
    steam = FakeSteam({}, pages={(1,): [[10, 11], [11, 12]]}, total=30)
    found = similarity.find_candidates(steam, [((1,), 4)])
    assert found == [10, 11, 12]
    assert steam.searches == [((1,), 0), ((1,), 25)]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"seed_app_ids": (1,)}, "between 2 and 10"),
        ({"seed_app_ids": tuple(range(11))}, "between 2 and 10"),
        ({"seed_app_ids": (1, 1)}, "only be picked once"),
        ({"seed_app_ids": (1, 2), "max_games": 0}, "Max games"),
        ({"seed_app_ids": (1, 2), "max_games": 501}, "Max games"),
        (
            {"seed_app_ids": (1, 2), "required_tag_ids": (5,), "excluded_tag_ids": (5,)},
            "both required and excluded",
        ),
    ],
)
def test_group_settings_rejects_bad_values(kwargs, message):
    with pytest.raises(ValueError, match=message):
        GroupSettings(**kwargs)


def test_rank_matches_filters_sorts_and_limits():
    seeds = {1: item(1, {10: 100, 11: 50}), 2: item(2, {10: 100, 12: 50})}
    profile = similarity.tag_profile(s.tag_weights for s in seeds.values())
    candidates = [
        item(1, {10: 100}),  # A seed showing up again in the search.
        item(3, {10: 100, 11: 50, 12: 50}),  # Very close.
        item(4, {10: 100, 99: 100}),  # Somewhat close.
        item(5, {10: 100, 11: 50, 12: 50}, item_type=11),  # A soundtrack.
        item(6, {10: 100, 11: 50, 12: 50}, reviews=3),  # Too few reviews.
        item(7, {10: 100, 11: 50, 12: 50}, reviews=None),  # No reviews.
        item(8, {10: 100, 11: 50, 66: 50}),  # Has an excluded tag.
        item(9, {50: 100}),  # Nothing in common.
    ]
    settings = GroupSettings(seed_app_ids=(1, 2), excluded_tag_ids=(66,), max_games=4)
    matches = similarity.rank_matches(profile, seeds, candidates, settings)

    assert [m.app_id for m in matches] == [1, 2, 3, 4]
    assert [m.is_seed for m in matches] == [True, True, False, False]
    assert matches[2].similarity_pct > matches[3].similarity_pct
    assert matches[2].shared_tag_ids[0] == 10


def test_rank_matches_breaks_ties_by_review_count():
    seeds = {1: item(1, {10: 1}), 2: item(2, {10: 1})}
    profile = similarity.tag_profile(s.tag_weights for s in seeds.values())
    candidates = [item(3, {10: 5}, reviews=50), item(4, {10: 5}, reviews=5000)]
    matches = similarity.rank_matches(profile, seeds, candidates, GroupSettings((1, 2)))
    assert [m.app_id for m in matches[2:]] == [4, 3]


def test_seeds_are_scored_against_the_other_seeds_only():
    seeds = {1: item(1, {10: 100}), 2: item(2, {10: 100}), 3: item(3, {20: 100})}
    profile = similarity.tag_profile(s.tag_weights for s in seeds.values())
    matches = similarity.rank_matches(profile, seeds, [], GroupSettings((1, 2, 3)))
    by_id = {m.app_id: m.similarity_pct for m in matches}
    assert by_id[1] == pytest.approx(by_id[2])
    assert by_id[3] == 0.0  # It shares nothing with the other two.


def test_build_preview_searches_with_specific_tags_and_ranks(fake_http):
    tag_names = {10: "Roguelike Deckbuilder", 11: "Singleplayer", 12: "Card Game", 9: "Strategy"}
    seeds = {
        1: item(1, {11: 200, 10: 150, 12: 100}),
        2: item(2, {11: 200, 10: 120, 12: 110, 9: 10}),
    }
    candidates = {3: item(3, {10: 100, 12: 90}), 4: item(4, {11: 100})}
    steam = FakeSteam({**seeds, **candidates}, pages={(10,): [[1, 3]], (12,): [[4]]}, total=2)
    settings = GroupSettings(seed_app_ids=(1, 2))

    preview = similarity.build_preview(steam, settings, tag_names)

    assert 11 not in preview.search_tag_ids  # "Singleplayer" is too generic to search with.
    assert preview.search_tag_ids[:2] == (10, 12)
    assert [m.app_id for m in preview.matches] == [1, 2, 3, 4]
    assert preview.candidates_checked == 2
    assert preview.settings == settings


def test_build_preview_needs_tag_data_for_every_seed():
    steam = FakeSteam({1: item(1, {10: 1}), 2: item(2, {})})
    with pytest.raises(ValueError, match=r"no tag data for these seed games: \[2, 3\]"):
        similarity.build_preview(steam, GroupSettings((1, 2, 3)), {})


def test_real_seeds_share_a_strong_profile(fake_http, fixture_json):
    items = SteamClient(fake_http(fixture_json("getitems_646570_2379780.json"))).get_store_items(
        [SLAY_THE_SPIRE, BALATRO]
    )
    profile = similarity.tag_profile(i.tag_weights for i in items.values())
    assert set(list(profile)[:3]) >= {CARD_GAME, ROGUELIKE_DECKBUILDER}
    score = similarity.similarity_pct(
        similarity.tag_profile([items[SLAY_THE_SPIRE].tag_weights]),
        items[BALATRO].tag_weights,
    )
    assert 50 < score < 100
