"""Tests for recording followers and most-wishlisted ranks."""

from datetime import date

from collector import catalog, interest
from collector.http_client import HttpError
from collector.steam import StoreItem, TagSearchPage

TODAY = date(2026, 11, 30)


class FakeSteam:
    """A fake SteamClient with a most-wishlisted list split into pages.

    Attributes:
        pages: Start position to app IDs on that page.
        total: The list's total length.
        items: App ID to StoreItem.
        asked_items: Every list of app IDs passed to get_store_items().
    """

    def __init__(self, pages, total, items=None):
        """Sets up the fake.

        Args:
            pages: Start position to app IDs.
            total: The list's total length.
            items: App ID to StoreItem.
        """
        self.pages = pages
        self.total = total
        self.items = items or {}
        self.asked_items = []

    def most_wishlisted(self, start=0):
        """Returns one saved page.

        Args:
            start: Where the page starts.

        Returns:
            The TagSearchPage.
        """
        return TagSearchPage(self.pages.get(start, []), self.total)

    def get_store_items(self, app_ids):
        """Returns the known items and remembers what was asked.

        Args:
            app_ids: Steam app IDs.

        Returns:
            App ID to StoreItem.
        """
        app_ids = list(app_ids)
        self.asked_items.append(app_ids)
        return {a: self.items[a] for a in app_ids if a in self.items}


def test_read_wishlist_order_reads_every_page_once():
    steam = FakeSteam({0: [5, 6], 50: [7, 5]}, total=60)
    assert interest.read_wishlist_order(steam, lambda _: None) == [5, 6, 7]


def test_collect_wishlist_ranks_saves_ranks_and_adds_new_games(monkeypatch):
    saved = {}
    monkeypatch.setattr(interest, "save_ranks", lambda conn, ranked, today: saved.update(r=ranked))
    monkeypatch.setattr(catalog, "known_ids", lambda conn, ids: {5})
    monkeypatch.setattr(
        catalog, "upsert_items", lambda conn, items, today: saved.update(added=list(items))
    )
    upcoming = StoreItem(6, "Beastfolk Barber", {1: 10}, None, None, 0)
    steam = FakeSteam({0: [5, 6]}, total=2, items={6: upcoming})
    assert interest.collect_wishlist_ranks(steam, None, TODAY) == [5, 6]
    assert saved["r"] == [5, 6]
    assert steam.asked_items == [[6]]  # Only the game that isn't in the catalog yet.
    assert saved["added"] == [upcoming]


def test_save_ranks_numbers_from_one():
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

    interest.save_ranks(Conn(), [40, 41, 42], TODAY)
    assert cursor.rows == [(40, TODAY, 1, 3), (41, TODAY, 2, 3), (42, TODAY, 3, 3)]


def test_collect_followers_saves_each_and_skips_failures(monkeypatch):
    answers = {1: 9877, 2: HttpError("steamcommunity.com failed", 503), 3: None, 4: 12}
    saved = {}

    def fetch(http, app_id):
        answer = answers[app_id]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(interest.community, "fetch_follower_count", fetch)
    monkeypatch.setattr(
        interest, "save_followers", lambda conn, app_id, n, today: saved.__setitem__(app_id, n)
    )
    steps = []
    assert (
        interest.collect_followers(None, None, [1, 2, 3, 4], TODAY, on_progress=steps.append) == 2
    )
    assert saved == {1: 9877, 4: 12}
    assert steps[0] == "Reading followers: 1 of 4 games"


def test_collect_followers_stops_when_asked(monkeypatch):
    monkeypatch.setattr(interest.community, "fetch_follower_count", lambda http, app_id: 1)
    monkeypatch.setattr(interest, "save_followers", lambda *args: None)
    answers = iter([True, False])
    assert (
        interest.collect_followers(None, None, [1, 2, 3], TODAY, keep_going=lambda: next(answers))
        == 1
    )
