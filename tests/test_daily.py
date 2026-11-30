"""Tests for the daily run, with Steam, SteamSpy, reviews and the database all faked."""

from datetime import date, timedelta

import pytest

from collector import __main__ as cli
from collector import daily, db, store
from collector.community import Review
from collector.http_client import HttpError
from collector.steam import AppDetails, Price, ReviewSummary, StoreItem
from collector.steamspy import SteamSpyApp

DAY = date(2026, 11, 29)
YESTERDAY = DAY - timedelta(days=1)


def item(app_id, tags=None, reviews=(1000, 90)):
    """Makes a StoreItem for tests.

    Args:
        app_id: Steam app ID.
        tags: Tag ID to weight.
        reviews: (count, percent positive), or None for no reviews.

    Returns:
        The StoreItem.
    """
    summary = ReviewSummary(reviews[0], reviews[1], "Very Positive") if reviews else None
    return StoreItem(
        app_id, f"Game {app_id}", tags if tags is not None else {1: 100}, summary, None, 0
    )


def details(app_id):
    """Makes AppDetails for tests.

    Args:
        app_id: Steam app ID.

    Returns:
        The AppDetails.
    """
    return AppDetails(
        app_id, f"Game {app_id}", "game", False, None, False, (), (), ("Indie",), None, "", None
    )


class FakeSteam:
    """A fake SteamClient whose answers come from dicts.

    Attributes:
        items: App ID to StoreItem.
        prices: App ID to Price (or None for free).
        players: App ID to player count, None, or an exception to raise.
        details: App ID to AppDetails (missing means no store page).
        broken: Names of methods that should fail completely.
    """

    def __init__(self, items=None, prices=None, players=None, details_by_id=None, broken=()):
        """Sets up the fake.

        Args:
            items: App ID to StoreItem.
            prices: App ID to Price or None.
            players: App ID to count, None, or an exception.
            details_by_id: App ID to AppDetails.
            broken: Method names that raise HttpError.
        """
        self.items = items or {}
        self.prices = prices or {}
        self.players = players or {}
        self.details = details_by_id or {}
        self.broken = set(broken)

    def _check(self, name):
        if name in self.broken:
            raise HttpError(f"{name} is down", 503)

    def get_store_items(self, app_ids):
        """Returns known items.

        Args:
            app_ids: Steam app IDs.

        Returns:
            App ID to StoreItem.
        """
        self._check("get_store_items")
        return {a: self.items[a] for a in app_ids if a in self.items}

    def get_tag_names(self):
        """Returns one tag name.

        Returns:
            Tag ID to name.
        """
        return {1: "Card Game"}

    def get_prices(self, app_ids):
        """Returns known prices.

        Args:
            app_ids: Steam app IDs.

        Returns:
            App ID to Price or None.
        """
        self._check("get_prices")
        return {a: self.prices[a] for a in app_ids if a in self.prices}

    def get_current_players(self, app_id):
        """Returns (or raises) the saved player count.

        Args:
            app_id: Steam app ID.

        Returns:
            The count, or None.
        """
        value = self.players.get(app_id)
        if isinstance(value, Exception):
            raise value
        return value

    def get_app_details(self, app_id):
        """Returns saved details.

        Args:
            app_id: Steam app ID.

        Returns:
            AppDetails or None.
        """
        return self.details.get(app_id)


class FakeConn:
    """A fake connection; only cursor() is used directly by the run."""

    def cursor(self):
        """Gives a do-nothing cursor.

        Returns:
            A context manager.
        """
        return _Null()


class _Null:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def db_calls(monkeypatch):
    """Replaces every store function with a fake that writes down its calls.

    Returns:
        A dict with the tracked games (editable) and the recorded calls.
    """
    calls = {
        "tracked": [1, 2],
        "due_details": [1],
        "due_reviews": [2],
        "snapshots": {},
        "earlier": {},
        "peaks": {},
        "log": [],
    }

    def save_snapshot(conn, app_id, day, values):
        # Today's numbers go in "snapshots"; numbers for earlier days go in "earlier".
        target = calls["snapshots"] if day == DAY else calls["earlier"].setdefault(day, {})
        target.setdefault(app_id, {}).update(values)

    def save_peaks(conn, app_id, peaks):
        calls["peaks"][app_id] = dict(peaks)

    monkeypatch.setattr(store, "tracked_games", lambda conn: list(calls["tracked"]))
    monkeypatch.setattr(store, "save_snapshot", save_snapshot)
    monkeypatch.setattr(store, "save_peaks", save_peaks)
    history = {1: {YESTERDAY: 950}, 2: {}}
    monkeypatch.setattr(
        daily.steamcharts, "daily_peaks", lambda http, app_id, today: history[app_id]
    )
    monkeypatch.setattr(
        store, "games_due_for_details", lambda conn, ids, days: calls["due_details"]
    )
    monkeypatch.setattr(
        store, "games_due_for_reviews", lambda conn, ids, days, limit: calls["due_reviews"][:limit]
    )
    for name in (
        "replace_game_tags",
        "save_details",
        "mark_unavailable",
        "save_reviews",
        "prune_reviews",
    ):
        monkeypatch.setattr(
            store, name, lambda *args, _name=name: calls["log"].append((_name, args[1:]))
        )
    spy = {1: SteamSpyApp(1, 900, 10, 20, 300, 120, 50, 5), 2: None}
    monkeypatch.setattr(daily.steamspy, "get_app", lambda http, app_id: spy[app_id])
    review = Review("a" * 64, 2, True, 1.0, DAY, "great synergies")
    monkeypatch.setattr(
        daily.community, "fetch_recent_reviews", lambda http, app_id, max_reviews: [review]
    )
    return calls


def full_steam(**overrides):
    """Makes a FakeSteam where everything works for games 1 and 2.

    Args:
        **overrides: FakeSteam arguments to replace.

    Returns:
        The FakeSteam.
    """
    args = dict(
        items={1: item(1), 2: item(2, reviews=None)},
        prices={1: Price(2499, 1999, 20, "USD"), 2: None},
        players={1: 1234, 2: None},
        details_by_id={1: details(1)},
    )
    args.update(overrides)
    return FakeSteam(**args)


def test_no_groups_means_nothing_to_do(db_calls):
    db_calls["tracked"] = []
    report = daily.run(FakeConn(), full_steam(), None, day=DAY)
    assert report.games == 0
    assert db_calls["snapshots"] == {} and db_calls["log"] == []


def test_full_run_saves_every_number(db_calls):
    report = daily.run(FakeConn(), full_steam(), None, day=DAY)

    game1 = db_calls["snapshots"][1]
    assert game1["review_pct_positive"] == 90
    assert (game1["price_final_cents"], game1["discount_pct"], game1["currency"]) == (
        1999,
        20,
        "USD",
    )
    assert game1["players_current"] == 1234
    assert (game1["owners_high"], game1["reviews_negative"]) == (20, 5)
    assert "players_peak" not in game1  # Peaks belong to the day they happened.
    assert db_calls["earlier"][YESTERDAY][1] == {"players_peak": 900}  # SteamSpy: yesterday.
    assert db_calls["peaks"] == {1: {YESTERDAY: 950}, 2: {}}  # SteamCharts history.
    game2 = db_calls["snapshots"][2]
    assert game2 == {
        "price_initial_cents": 0,
        "price_final_cents": 0,
        "discount_pct": 0,
    }  # Free game.

    logged = [name for name, _ in db_calls["log"]]
    assert logged == ["replace_game_tags", "save_details", "save_reviews", "prune_reviews"]
    assert report.done == {
        "ratings": 1,
        "tags": 2,
        "prices": 2,
        "players": 1,
        "steamspy": 1,
        "history": 1,
        "details": 1,
        "reviews": 1,
    }
    assert report.problems == []


def test_games_without_a_store_page_are_marked(db_calls):
    db_calls["due_details"] = [2]
    daily.run(FakeConn(), full_steam(), None, day=DAY)
    assert ("mark_unavailable", (2,)) in db_calls["log"]


def test_one_failing_game_does_not_stop_the_others(db_calls):
    steam = full_steam(players={1: HttpError("timeout", None), 2: 77})
    report = daily.run(FakeConn(), steam, None, day=DAY)
    assert db_calls["snapshots"][2]["players_current"] == 77
    assert "players_current" not in db_calls["snapshots"][1]
    assert report.problems == ["players 1: timeout"]


def test_a_failing_step_is_reported_and_the_run_goes_on(db_calls):
    report = daily.run(FakeConn(), full_steam(broken={"get_store_items"}), None, day=DAY)
    assert report.problems == ["ratings all: get_store_items is down"]
    assert db_calls["snapshots"][1]["players_current"] == 1234


def test_reviews_can_be_skipped(db_calls):
    report = daily.run(FakeConn(), full_steam(), None, day=DAY, review_games=0)
    assert "reviews" not in report.done
    assert not any(name == "save_reviews" for name, _ in db_calls["log"])


def test_report_summary():
    report = daily.Report(games=3)
    report.ok("players", 2)
    report.failed("players", 9, HttpError("HTTP 500", 500))
    assert report.summary() == "3 games; players 2; 1 problems"


def test_cli_without_database_url_exits_2(monkeypatch, tmp_path):
    def missing():
        raise db.MissingDatabaseUrlError("DATABASE_URL is not set.")

    monkeypatch.setattr(db, "database_url", missing)
    assert cli.main(["--log-file", str(tmp_path / "run.log")]) == 2
    assert "DATABASE_URL is not set" in (tmp_path / "run.log").read_text(encoding="utf-8")


def test_snapshot_query_keeps_saved_values_when_new_ones_are_missing():
    text = store.snapshot_query(["players_current", "currency"]).as_string(None)
    assert 'COALESCE(EXCLUDED."players_current", game_snapshots."players_current")' in text
    assert "ON CONFLICT (app_id, snapshot_date)" in text
    assert text.count("%s") == 4


@pytest.mark.parametrize("columns", [["app_id"], ["players_current; DROP TABLE games"], []])
def test_snapshot_query_rejects_other_columns(columns):
    with pytest.raises(ValueError, match="Can't write these snapshot columns"):
        store.snapshot_query(columns)


def test_run_can_cover_just_some_games_and_reports_steps(db_calls):
    steps = []
    report = daily.run(FakeConn(), full_steam(), None, day=DAY, app_ids=[1], on_step=steps.append)
    assert report.games == 1
    assert set(db_calls["snapshots"]) == {1}
    assert steps == ["ratings", "prices", "players", "steamspy", "history", "details", "reviews"]
