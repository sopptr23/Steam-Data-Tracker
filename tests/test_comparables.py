"""Tests for comparing a game or idea with similar past games."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from collector import comparables, outcomes
from collector.comparables import Target
from collector.http_client import HttpError
from collector.outcomes import Outcome
from collector.steam import (
    Price,
    ReviewHistogram,
    ReviewRollup,
    ReviewSummary,
    StoreItem,
    TagSearchPage,
)

TODAY = date(2026, 11, 30)
TWO_YEARS_AGO = date(2024, 11, 1)
ROGUELIKE, DECKBUILDER, SINGLEPLAYER = 1716, 1091588, 4182
TAG_NAMES = {ROGUELIKE: "Roguelike", DECKBUILDER: "Deckbuilder", SINGLEPLAYER: "Singleplayer"}


def item(app_id, tags=None, launch=TWO_YEARS_AGO, item_type=0, reviews=50):
    """Makes a StoreItem for tests.

    Args:
        app_id: Steam app ID.
        tags: Tag ID to weight. Defaults to Roguelike + Deckbuilder.
        launch: The launch date.
        item_type: Steam's app type number. 0 is a full game.
        reviews: Review count, or None for no reviews.

    Returns:
        The StoreItem.
    """
    summary = ReviewSummary(reviews, 80, "Positive") if reviews is not None else None
    weights = {ROGUELIKE: 100, DECKBUILDER: 80} if tags is None else tags
    return StoreItem(app_id, f"Game {app_id}", weights, summary, launch, item_type)


def monthly_graph(launch, *counts):
    """Makes a monthly review graph with the given reviews in months 1, 2, 3 and so on.

    Args:
        launch: The launch date (its month is month 1).
        *counts: Positive reviews per month.

    Returns:
        The ReviewHistogram.
    """
    rollups = []
    year, month = launch.year, launch.month
    for count in counts:
        rollups.append(ReviewRollup(date(year, month, 1), count, 0))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return ReviewHistogram(launch, "month", tuple(rollups))


class FakeSteam:
    """A fake SteamClient that answers from dicts instead of calling Steam.

    Attributes:
        items: App ID to StoreItem.
        results: (tag IDs, start) to the app IDs on that result page.
        total: Total result count reported for every search.
        prices: App ID to Price (or None for free).
        graphs: App ID to ReviewHistogram, or an exception to raise.
        searches: Every (tag IDs, start) searched so far.
        graph_requests: Every app ID whose review graph was asked for.
    """

    def __init__(self, items, results=None, total=1000, prices=None, graphs=None):
        """Sets up the fake.

        Args:
            items: App ID to StoreItem.
            results: (tag IDs, start) to app IDs. Searches not listed return nothing.
            total: Total result count to report.
            prices: App ID to Price or None.
            graphs: App ID to ReviewHistogram or an exception.
        """
        self.items = items
        self.results = results or {}
        self.total = total
        self.prices = prices or {}
        self.graphs = graphs or {}
        self.searches = []
        self.graph_requests = []
        self.coming_soon = set()

    def get_store_items(self, app_ids):
        """Returns the known items.

        Args:
            app_ids: Steam app IDs.

        Returns:
            App ID to StoreItem.
        """
        return {a: self.items[a] for a in app_ids if a in self.items}

    def search_by_tags(self, tag_ids, start=0):
        """Returns one saved result page.

        Args:
            tag_ids: The tags searched for.
            start: Result offset.

        Returns:
            The TagSearchPage.
        """
        key = (tuple(tag_ids), start)
        self.searches.append(key)
        return TagSearchPage(list(self.results.get(key, [])), self.total)

    def get_app_details(self, app_id):
        """Says whether a game is still coming soon, from the ``coming_soon`` set.

        Args:
            app_id: Steam app ID.

        Returns:
            A stand-in with just ``coming_soon``.
        """
        return SimpleNamespace(coming_soon=app_id in self.coming_soon)

    def get_prices(self, app_ids):
        """Returns the known prices.

        Args:
            app_ids: Steam app IDs.

        Returns:
            App ID to Price or None, for the ones it knows.
        """
        return {a: self.prices[a] for a in app_ids if a in self.prices}

    def get_review_histogram(self, app_id):
        """Returns a saved review graph.

        Args:
            app_id: Steam app ID.

        Returns:
            The histogram, or None.

        Raises:
            Exception: If the saved answer is an exception.
        """
        self.graph_requests.append(app_id)
        graph = self.graphs.get(app_id)
        if isinstance(graph, Exception):
            raise graph
        return graph


class FakeOutcomeStore:
    """Stands in for the database a check reads: saved outcomes, the catalog, and followers.

    The catalog counts as not built yet unless a test says otherwise, so checks use the fake
    store search.

    Attributes:
        saved: App ID to Outcome.
        catalog_items: What catalog.candidates() returns once the catalog counts as built.
    """

    def __init__(self, monkeypatch, saved=None, catalog_items=None):
        """Points the database lookups a check makes at this fake.

        Args:
            monkeypatch: Pytest's monkeypatch fixture.
            saved: Outcomes that are already saved.
            catalog_items: Catalog games to use instead of store searches, or None.
        """
        self.saved = dict(saved or {})
        self.catalog_items = catalog_items
        monkeypatch.setattr(comparables.catalog, "is_ready", lambda conn: catalog_items is not None)
        monkeypatch.setattr(
            comparables.catalog, "candidates", lambda conn, tags, today, age: list(catalog_items)
        )
        monkeypatch.setattr(
            comparables.interest,
            "latest",
            lambda conn, app_id: {"followers": 9877, "wishlist_rank": 244, "wishlist_out_of": 5377},
        )
        monkeypatch.setattr(
            comparables.interest, "followers_near_rank", lambda conn, app_id, rank: None
        )
        monkeypatch.setattr(
            outcomes,
            "load_outcomes",
            lambda conn, ids: {a: self.saved[a] for a in ids if a in self.saved},
        )
        monkeypatch.setattr(
            outcomes, "save_outcome", lambda conn, app_id, o: self.saved.__setitem__(app_id, o)
        )


def usd(cents):
    """Makes a US dollar Price with no discount.

    Args:
        cents: The price in cents.

    Returns:
        The Price.
    """
    return Price(cents, cents, 0, "USD")


@pytest.mark.parametrize(
    ("cents", "band"),
    [
        (None, "free"),
        (0, "free"),
        (999, "under_10"),
        (1000, "10_to_20"),
        (1999, "10_to_20"),
        (2000, "20_up"),
    ],
)
def test_price_band(cents, band):
    assert comparables.price_band(cents) == band


def test_concept_target_weights_tags_in_order():
    target = comparables.concept_target("Idea", [DECKBUILDER, ROGUELIKE, 9], 0)
    assert target.profile == {DECKBUILDER: 1.0, ROGUELIKE: 0.9, 9: 0.8}
    assert target.price_cents is None  # Free.
    assert (target.app_id, target.launch_date) == (None, None)


@pytest.mark.parametrize("tags", [[1], list(range(11)), [1, 1]])
def test_concept_target_needs_2_to_10_different_tags(tags):
    with pytest.raises(ValueError):
        comparables.concept_target("Idea", tags, None)


def test_game_target_uses_tags_list_price_and_launch():
    steam = FakeSteam(
        {5: item(5, launch=date(2026, 9, 1))}, prices={5: Price(1999, 999, 50, "USD")}
    )
    target = comparables.game_target(steam, 5, TODAY)
    assert target.name == "Game 5"
    assert target.profile == {ROGUELIKE: 1.0, DECKBUILDER: 0.8}
    assert target.price_cents == 1999  # The normal price, not the sale price.
    assert target.launch_date == date(2026, 9, 1)


def test_game_target_not_out_yet():
    steam = FakeSteam({5: item(5, launch=date(2027, 3, 1))})
    assert comparables.game_target(steam, 5, TODAY).launch_date is None


@pytest.mark.parametrize("game", [None, item(5, tags={}), item(5, item_type=4)])
def test_game_target_needs_a_full_game_with_tags(game):
    steam = FakeSteam({5: game} if game else {})
    with pytest.raises(ValueError):
        comparables.game_target(steam, 5, TODAY)


def test_sample_offsets():
    assert comparables.sample_offsets(0, 4) == [0]
    assert comparables.sample_offsets(30, 4) == [0, 25]
    assert comparables.sample_offsets(100, 4) == [0, 25, 50, 75]
    assert comparables.sample_offsets(1000, 4) == [125, 375, 625, 875]


def test_sample_candidates_spreads_pages_over_a_long_list():
    steam = FakeSteam(
        {},
        results={((1,), 0): [1, 2], ((1,), 125): [3], ((1,), 875): [4, 3]},
        total=1000,
    )
    found = comparables.sample_candidates(steam, [((1,), 4)])
    # The first page only tells us the total; the most popular games don't get extra weight.
    assert found == [3, 4]
    assert steam.searches == [((1,), 0), ((1,), 125), ((1,), 375), ((1,), 625), ((1,), 875)]


def test_sample_candidates_reads_a_short_list_from_the_top():
    steam = FakeSteam({}, results={((1,), 0): [1, 2], ((1,), 25): [3]}, total=30)
    assert comparables.sample_candidates(steam, [((1,), 4)]) == [1, 2, 3]
    assert steam.searches == [((1,), 0), ((1,), 25)]


def test_generic_tags_fill_the_search_but_only_in_pairs():
    horror, coop, funny, single = 1667, 3843, 4136, 4182
    generic = {coop, funny, single}
    profile = {horror: 1.0, coop: 0.9, funny: 0.8, single: 0.7}
    tags = comparables.choose_search_tags(profile, generic)
    assert tags == (horror, coop, funny)
    queries = comparables.search_queries(tags, generic)
    assert [q for q, _ in queries] == [(horror,), (horror, coop), (horror, funny), (coop, funny)]
    assert {pages for _, pages in queries} == {comparables.PAGES_PER_SEARCH}


def test_search_tags_need_one_specific_tag():
    assert comparables.choose_search_tags({1: 1.0, 2: 0.9}, {1, 2}) == ()
    assert comparables.choose_search_tags({7: 1.0, 8: 0.9, 9: 0.8, 1: 0.5}, {1}) == (7, 8, 9)


def test_in_window():
    assert comparables.in_window(TODAY - timedelta(days=365), TODAY) is True
    assert comparables.in_window(TODAY - timedelta(days=364), TODAY) is False
    assert comparables.in_window(TODAY - timedelta(days=comparables.MAX_AGE_DAYS), TODAY)
    assert not comparables.in_window(TODAY - timedelta(days=comparables.MAX_AGE_DAYS + 1), TODAY)
    assert comparables.in_window(None, TODAY) is False


def test_score_candidates_keeps_flops_and_drops_the_rest():
    candidates = [
        item(1, tags={ROGUELIKE: 100}),
        item(2, reviews=None),  # No reviews: kept, it's a flop not noise.
        item(3, item_type=4),  # DLC.
        item(4, tags={}),  # No tags.
        item(5, launch=date(2026, 6, 1)),  # Less than a year old.
        item(6, launch=date(2019, 1, 1)),  # More than 6 years old.
        item(7, launch=None),  # Not out.
        item(8),
    ]
    profile = {ROGUELIKE: 1.0, DECKBUILDER: 0.8}
    scored = comparables.score_candidates(profile, candidates, set(), TODAY)
    assert [(i.app_id, pct) for i, pct in scored] == [(2, 100.0), (8, 100.0), (1, 78.1)]


def test_pick_comparables_filters_by_price_band():
    scored = [(item(a), 90.0 - a) for a in (1, 2, 3, 4)]
    steam = FakeSteam({}, prices={1: usd(2499), 2: usd(1499), 3: None})  # 4 has no price.
    any_price = comparables.pick_comparables(steam, scored, band=None, limit=3)
    assert [(c.app_id, c.price_cents) for c in any_price] == [(1, 2499), (2, 1499), (3, None)]
    mid = comparables.pick_comparables(steam, scored, band="10_to_20")
    assert [c.app_id for c in mid] == [2]
    free = comparables.pick_comparables(steam, scored, band="free")
    assert [c.app_id for c in free] == [3]  # 4's price is unknown, so it's left out.


def test_pick_comparables_leaves_out_loose_matches():
    scored = [(item(1), 72.0), (item(2), 50.0), (item(3), 49.9)]
    steam = FakeSteam({}, prices={1: usd(999), 2: usd(999), 3: usd(999)})
    assert [c.app_id for c in comparables.pick_comparables(steam, scored, band=None)] == [1, 2]


def test_fetch_outcomes_saves_full_years_and_skips_failures(monkeypatch):
    cached = Outcome(TWO_YEARS_AGO, (5,) * 12)
    store = FakeOutcomeStore(monkeypatch, {1: cached})
    steam = FakeSteam(
        {},
        graphs={
            2: monthly_graph(TWO_YEARS_AGO, 10, 20),
            3: HttpError("store.steampowered.com/appreviewhistogram/3 failed", 500),
            4: monthly_graph(date(2026, 6, 1), 10),  # Not a full year: used nowhere, not saved.
        },
    )
    steps = []
    found = comparables.fetch_outcomes(None, steam, [1, 2, 3, 4, 5], TODAY, steps.append)
    assert set(found) == {1, 2}
    assert found[2].year_one == 30
    assert steam.graph_requests == [2, 3, 4, 5]  # Not 1: it was saved.
    assert set(store.saved) == {1, 2}
    assert steps[0] == "Getting first-year reviews for 1 of 4 games"


def _catalog():
    """Makes a small fake store: a released game, 3 similar past games, and 1 too-new game.

    Returns:
        A FakeSteam.
    """
    items = {
        100: item(100, launch=date(2026, 8, 15)),  # The game being checked.
        1: item(1),
        2: item(2, tags={ROGUELIKE: 100}),
        3: item(3, tags={DECKBUILDER: 100, SINGLEPLAYER: 50}),
        4: item(4, launch=date(2026, 5, 1)),
    }
    pages = {((ROGUELIKE,), 0): [100, 1, 2, 4], ((DECKBUILDER,), 0): [1, 3]}
    graphs = {
        1: monthly_graph(TWO_YEARS_AGO, 100, 100, 100),
        2: monthly_graph(TWO_YEARS_AGO, 5),
        3: monthly_graph(TWO_YEARS_AGO, 1000, 500),
        100: monthly_graph(date(2026, 8, 15), 40, 40, 40, 1),
    }
    prices = {100: usd(1499), 1: usd(2499), 2: usd(999), 3: usd(1499)}
    return FakeSteam(items, results=pages, total=20, prices=prices, graphs=graphs)


def test_compare_a_released_game(monkeypatch):
    FakeOutcomeStore(monkeypatch)
    steam = _catalog()
    target = comparables.game_target(steam, 100, TODAY)
    steps = []
    result = comparables.compare(
        None, steam, target, TAG_NAMES, today=TODAY, on_progress=steps.append
    )

    assert result["target"]["name"] == "Game 100"
    assert result["target"]["launch_date"] == "2026-08-15"
    assert result["target"]["reviews_so_far"] == 121
    assert result["target"]["reviews_by_month"][:4] == [40, 80, 120, 121]
    assert result["target"]["tags"] == ["Roguelike", "Deckbuilder"]
    assert result["target"]["price_band"] == "10_to_20"
    assert [c["app_id"] for c in result["comparables"]] == [1, 2, 3]  # Not 100 itself or 4.
    assert [c["year_one_reviews"] for c in result["comparables"]] == [300, 5, 1500]
    assert result["summary"]["median"] == 300
    assert result["summary"]["share_over"] == ((100, 2 / 3), (1000, 1 / 3), (10000, 0.0))
    assert result["pace"]["reviews"] == 121
    assert result["pace"]["ahead_of_pct"] == 33.3  # Ahead of game 2 only, 3.5 months in.
    assert result["candidates_checked"] == 3
    assert result["similarity_median"] == 78.1
    assert result["min_similarity_pct"] == 50.0
    # Months 1 and 3 have passed. Every similar game was flat after 3.5 months, so the
    # forecast stays at 121.
    assert [(f["month"], f["mid"], f["method"], f["due_date"]) for f in result["forecast"]] == [
        (6, 121, "growth", "2027-02-14"),
        (12, 121, "growth", "2027-08-16"),
    ]
    assert result["checked_on"] == "2026-11-30"
    assert steps[0] == "Finding similar games"


def test_compare_skips_pace_for_a_game_out_less_than_a_week(monkeypatch):
    FakeOutcomeStore(monkeypatch)
    steam = _catalog()
    target = comparables.game_target(steam, 100, date(2026, 8, 20))
    result = comparables.compare(None, steam, target, TAG_NAMES, today=date(2026, 8, 20))
    assert result["pace"] is None
    assert result["target"]["age_days"] == 5
    assert result["target"]["reviews_so_far"] == 121


def test_compare_an_idea_has_no_pace_and_can_stick_to_its_price_band(monkeypatch):
    FakeOutcomeStore(monkeypatch)
    steam = _catalog()
    target = comparables.concept_target("Idea", [ROGUELIKE, DECKBUILDER], 1499)
    result = comparables.compare(None, steam, target, TAG_NAMES, same_price_band=True, today=TODAY)
    assert result["pace"] is None
    assert result["target"]["launch_date"] is None
    assert [c["app_id"] for c in result["comparables"]] == [3]  # The only $10 to $19.99 game.
    assert result["same_price_band"] is True
    first = result["forecast"][0]
    assert (first["month"], first["mid"], first["method"], first["due_date"]) == (
        1,
        1000,
        "similar games",
        None,
    )


def test_compare_with_nothing_similar(monkeypatch):
    FakeOutcomeStore(monkeypatch)
    target = Target("Idea", None, {ROGUELIKE: 1.0, DECKBUILDER: 0.9}, None, None)
    result = comparables.compare(None, FakeSteam({}), target, TAG_NAMES, today=TODAY)
    assert result["summary"] is None
    assert result["comparables"] == []
    assert result["forecast"] == []


def test_actuals_fill_in_the_points_that_have_passed():
    steam = _catalog()
    real = comparables.actuals(steam, 100, TODAY)
    assert real["launch_date"] == "2026-08-15"
    assert [(a["month"], a["reviews"]) for a in real["actuals"]] == [
        (1, 40),
        (3, 120),
        (6, None),
        (12, None),
    ]
    assert real["actuals"][0]["due_date"] == "2026-09-15"


def test_actuals_for_a_game_not_out_yet():
    assert comparables.actuals(FakeSteam({}), 5, TODAY) == {"launch_date": None, "actuals": []}


def test_compare_uses_the_catalog_once_it_is_built(monkeypatch):
    steam = _catalog()
    catalog_games = [steam.items[1], steam.items[3]]
    FakeOutcomeStore(monkeypatch, catalog_items=catalog_games)
    steam.results = {}  # No store searches should be needed.
    target = comparables.concept_target("Idea", [ROGUELIKE, DECKBUILDER], 1499)
    result = comparables.compare(None, steam, target, TAG_NAMES, today=TODAY)
    assert steam.searches == []
    assert result["candidates_source"] == "catalog"
    assert [c["app_id"] for c in result["comparables"]] == [1, 3]


def test_compare_adds_a_steam_games_followers_and_rank(monkeypatch):
    FakeOutcomeStore(monkeypatch)
    steam = _catalog()
    target = comparables.game_target(steam, 100, TODAY)
    result = comparables.compare(None, steam, target, TAG_NAMES, today=TODAY)
    assert (result["target"]["followers"], result["target"]["wishlist_rank"]) == (9877, 244)
    idea = comparables.concept_target("Idea", [ROGUELIKE, DECKBUILDER], None)
    assert (
        "followers" not in comparables.compare(None, steam, idea, TAG_NAMES, today=TODAY)["target"]
    )


def test_compare_an_upcoming_game_forecasts_from_its_followers(monkeypatch):
    FakeOutcomeStore(monkeypatch)
    steam = _catalog()
    steam.items[101] = item(101, launch=date(2027, 3, 1))
    target = comparables.game_target(steam, 101, TODAY)
    result = comparables.compare(None, steam, target, TAG_NAMES, today=TODAY)
    # 9,877 followers make a launch week of 82 to 494 (likely 219). Month 1 is 1.4 times that.
    week = result["launch_week"]
    assert (week["low"], week["mid"], week["high"]) == (82, 219, 494)
    assert [e["basis"] for e in week["estimates"]] == ["followers"]
    first = result["forecast"][0]
    assert (first["month"], first["low"], first["mid"], first["high"]) == (1, 115, 307, 692)
    assert {f["method"] for f in result["forecast"]} == {"followers"}
    # Similar games grew 1, 1.5 and 3 times from month 1 to month 3; the middle is 1.5.
    assert result["forecast"][1]["mid"] == round(219 * 1.4 * 1.5)


def test_compare_without_followers_falls_back_on_similar_games(monkeypatch):
    FakeOutcomeStore(monkeypatch)
    monkeypatch.setattr(comparables.interest, "latest", lambda conn, app_id: {})
    steam = _catalog()
    steam.items[101] = item(101, launch=date(2027, 3, 1))
    target = comparables.game_target(steam, 101, TODAY)
    result = comparables.compare(None, steam, target, TAG_NAMES, today=TODAY)
    assert result["launch_week"] is None
    assert {f["method"] for f in result["forecast"]} == {"similar games"}


def test_a_game_on_its_launch_day_still_coming_soon_is_not_out():
    steam = FakeSteam({5: item(5, launch=date(2026, 12, 1))})
    steam.coming_soon.add(5)
    assert comparables.game_target(steam, 5, date(2026, 12, 1)).launch_date is None
    steam.coming_soon.clear()  # Unlocked later that day.
    assert comparables.game_target(steam, 5, date(2026, 12, 1)).launch_date == date(2026, 12, 1)


def test_a_game_in_its_first_month_still_forecasts_from_followers(monkeypatch):
    FakeOutcomeStore(monkeypatch)
    steam = _catalog()
    target = comparables.game_target(steam, 100, date(2026, 8, 20))
    result = comparables.compare(None, steam, target, TAG_NAMES, today=date(2026, 8, 20))
    assert result["launch_week"]["mid"] == 219
    forecast = result["forecast"]
    assert {f["method"] for f in forecast} == {"followers"}
    # Never below the 121 reviews it already has, and due dates count from launch.
    assert all(f["low"] >= 121 for f in forecast)
    assert forecast[0]["due_date"] == "2026-09-15"


def test_too_few_similar_games_borrow_growth_from_every_saved_game(monkeypatch):
    FakeOutcomeStore(monkeypatch)
    monkeypatch.setattr(outcomes, "MIN_GROWTH_GAMES", 4)  # The 3 similar games aren't enough.
    doubled = Outcome(TWO_YEARS_AGO, (10, 15, 20, *[20] * 9))
    monkeypatch.setattr(outcomes, "load_all_outcomes", lambda conn: [doubled] * 4)
    steam = _catalog()
    steam.items[101] = item(101, launch=date(2027, 3, 1))
    target = comparables.game_target(steam, 101, TODAY)
    result = comparables.compare(None, steam, target, TAG_NAMES, today=TODAY)
    assert result["launch_week"]["growth_from"] == "all saved games"
    month_three = result["forecast"][1]
    assert (month_three["mid"], month_three["method"]) == (round(219 * 1.4 * 2), "followers")
