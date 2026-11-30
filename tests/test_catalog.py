"""Tests for the game catalog: the first crawl, new releases, and reading games back."""

from datetime import date

import pytest

from collector import catalog, jobs
from collector.http_client import HttpError
from collector.steam import ReviewSummary, StoreItem, TagSearchPage

TODAY = date(2026, 11, 30)


def item(app_id, released, item_type=0, early=None, reviews=10):
    """Makes a StoreItem for tests.

    Args:
        app_id: Steam app ID.
        released: Full release date, or None if not out.
        item_type: Steam's app type number. 0 is a full game.
        early: Early Access start date, or None.
        reviews: Review count, or None for no reviews.

    Returns:
        The StoreItem.
    """
    summary = ReviewSummary(reviews, 80, "Positive") if reviews else None
    return StoreItem(app_id, f"Game {app_id}", {1: 100, 2: 50}, summary, released, item_type, early)


class FakeSteam:
    """A fake SteamClient with a newest-first game list split into pages.

    Attributes:
        pages: Start position to app IDs on that page.
        items: App ID to StoreItem.
        starts: Every start position read so far.
    """

    def __init__(self, pages, items):
        """Sets up the fake.

        Args:
            pages: Start position to app IDs.
            items: App ID to StoreItem.
        """
        self.pages = pages
        self.items = items
        self.starts = []

    def list_by_release(self, start=0):
        """Returns one saved page.

        Args:
            start: Where the page starts.

        Returns:
            The TagSearchPage.
        """
        self.starts.append(start)
        return TagSearchPage(self.pages.get(start, []), 10_000)

    def get_store_items(self, app_ids):
        """Returns the known items.

        Args:
            app_ids: Steam app IDs.

        Returns:
            App ID to StoreItem.
        """
        return {a: self.items[a] for a in app_ids if a in self.items}


@pytest.fixture
def fake_db(monkeypatch):
    """Replaces the catalog's database calls with an in-memory store.

    Returns:
        A dict with "saved" (app ID to StoreItem) and "jobs" (job name to JobState).
    """
    state = {"saved": {}, "jobs": {}}

    def upsert(conn, items, today):
        games = [i for i in items if i.is_game]
        state["saved"].update((i.app_id, i) for i in games)
        return len(games)

    monkeypatch.setattr(catalog, "upsert_items", upsert)
    monkeypatch.setattr(catalog, "known_ids", lambda conn, ids: set(ids) & set(state["saved"]))
    monkeypatch.setattr(
        jobs, "get_state", lambda conn, job: state["jobs"].get(job, jobs.JobState())
    )
    monkeypatch.setattr(
        jobs,
        "save_progress",
        lambda conn, job, cursor, finished: state["jobs"].__setitem__(
            job, jobs.JobState(None, cursor, finished)
        ),
    )
    return state


def test_crawl_runs_until_games_are_older_than_6_years(fake_db):
    items = {
        1: item(1, date(2026, 11, 1)),
        2: item(2, date(2023, 5, 1), item_type=4),  # DLC: not saved.
        3: item(3, date(2021, 1, 1)),
        4: item(4, date(2020, 1, 1)),  # Too old, and so is everything on its page.
    }
    steam = FakeSteam({0: [1, 2], 50: [3], 100: [4]}, items)
    steps = []
    assert catalog.crawl_all(steam, None, TODAY, lambda: True, steps.append) is True
    assert steam.starts == [0, 50, 100]
    assert set(fake_db["saved"]) == {1, 3, 4}
    assert fake_db["jobs"][catalog.FULL_CRAWL_JOB] == jobs.JobState(None, 150, True)
    assert steps[-1] == "Building the game catalog: 150 games read"
    # Once finished, it doesn't read anything again.
    assert catalog.crawl_all(steam, None, TODAY, lambda: True) is True
    assert steam.starts == [0, 50, 100]


def test_crawl_stops_when_asked_and_picks_up_later(fake_db):
    steam = FakeSteam({0: [1], 50: [2], 100: []}, {1: item(1, TODAY), 2: item(2, TODAY)})
    calls = iter([True, False])
    assert catalog.crawl_all(steam, None, TODAY, lambda: next(calls)) is False
    assert fake_db["jobs"][catalog.FULL_CRAWL_JOB] == jobs.JobState(None, 50, False)

    assert catalog.crawl_all(steam, None, TODAY, lambda: True) is True  # The empty page ends it.
    assert steam.starts == [0, 50, 100]


def test_add_new_games_stops_at_a_page_with_nothing_new(fake_db):
    fake_db["saved"][3] = item(3, TODAY)
    steam = FakeSteam(
        {0: [1, 2], 50: [3], 100: [9]},
        {1: item(1, TODAY), 2: item(2, TODAY), 3: item(3, TODAY, reviews=99)},
    )
    assert catalog.add_new_games(steam, None, TODAY, lambda _: None) == 2
    assert steam.starts == [0, 50]
    assert fake_db["saved"][3].reviews.review_count == 99  # Known games get updated too.


def test_rows_and_items_round_trip():
    early = item(5, date(2025, 3, 1), early=date(2024, 6, 1))
    row = catalog._row(early, TODAY)
    assert row == (5, "Game 5", date(2024, 6, 1), False, [1, 2], [100, 50], 10, 80)
    upcoming = catalog._row(item(6, None, reviews=None), TODAY)
    assert (upcoming[2], upcoming[3], upcoming[6], upcoming[7]) == (None, True, 0, None)

    back = catalog._item((5, "Game 5", date(2024, 6, 1), [1, 2], [100, 50], 10, 80))
    assert back.launch_date == date(2024, 6, 1)
    assert back.tag_weights == {1: 100, 2: 50}
    assert back.is_game
    assert back.reviews.review_count == 10
    assert catalog._item((6, "Game 6", None, [], [], 0, None)).reviews is None


def test_upsert_skips_anything_that_is_not_a_full_game():
    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def executemany(self, sql, rows):
            self.rows = list(rows)

    cursor = Cursor()

    class Conn:
        def cursor(self):
            return cursor

    games = [item(1, TODAY), item(2, TODAY, item_type=11)]
    assert catalog.upsert_items(Conn(), games, TODAY) == 1
    assert [row[0] for row in cursor.rows] == [1]
    assert catalog.upsert_items(Conn(), [], TODAY) == 0


def test_long_jobs_wait_out_too_many_requests():
    answers = iter([HttpError("store.steampowered.com failed", 429), "page"])

    def call():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    naps = []
    assert jobs.patiently(call, sleep=naps.append) == "page"
    assert naps == [jobs.COOL_DOWN_SECONDS]


def test_long_jobs_give_up_after_a_few_waits_or_on_other_errors():
    def refused():
        raise HttpError("store.steampowered.com failed", 429)

    naps = []
    with pytest.raises(HttpError):
        jobs.patiently(refused, sleep=naps.append, max_cool_downs=2)
    assert len(naps) == 2

    def broken():
        raise HttpError("store.steampowered.com failed", 500)

    with pytest.raises(HttpError):
        jobs.patiently(broken, sleep=naps.append)
    assert len(naps) == 2  # No waiting for errors that aren't about speed.
