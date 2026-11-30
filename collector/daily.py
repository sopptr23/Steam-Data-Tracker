"""The daily run: gets the latest numbers for every game in a group and saves them.

Steps, in order:

1. Ratings and tags for every game (a few big batched requests).
2. Prices and discounts for every game (batched too).
3. How many people are playing right now, one request per game.
4. SteamSpy's owners, playtime, review counts, and yesterday's peak players, one per game.
5. Daily peak players for the last 30 days from SteamCharts, one request per game.
6. Store details (genres, release date, and so on), but only for games not checked in a week.
7. The newest reviews for some of the games, so each game gets fresh reviews about weekly.

If one game fails, the problem gets logged and the run moves on to the next game. Running it
twice in one day just updates that day's numbers.

Typical usage example:

  with db.connect(db.database_url()) as conn:
      report = run(conn, SteamClient(http), http)
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

import psycopg

from collector import community, steamcharts, steamspy, store
from collector.http_client import HttpClient, HttpError
from collector.steam import SteamClient

logger = logging.getLogger(__name__)

DETAILS_MAX_AGE_DAYS = 7
REVIEWS_MAX_AGE_DAYS = 7
REVIEW_GAMES_PER_RUN = 50
REVIEWS_PER_GAME = 100
PROGRESS_EVERY = 50


@dataclass
class Report:
    """What happened during a run.

    Attributes:
        games: How many games were tracked.
        done: Step name to how many games it worked for.
        problems: One line per thing that failed, like "players 12345: HTTP 500".
    """

    games: int = 0
    done: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def ok(self, step: str, count: int = 1) -> None:
        """Counts games a step worked for.

        Args:
            step: The step's name.
            count: How many games to add.
        """
        self.done[step] = self.done.get(step, 0) + count

    def failed(self, step: str, app_id: int | None, error: Exception) -> None:
        """Notes something that went wrong, and logs it.

        Args:
            step: The step's name.
            app_id: The game it failed for, or None if the whole step failed.
            error: What went wrong.
        """
        line = f"{step} {app_id if app_id is not None else 'all'}: {error}"
        self.problems.append(line)
        logger.warning("Problem with %s", line)

    def summary(self) -> str:
        """Writes a one-line summary of the run.

        Returns:
            Something like "300 games; players 298, steamspy 300; 2 problems".
        """
        steps = ", ".join(f"{step} {n}" for step, n in self.done.items()) or "nothing saved"
        return f"{self.games} games; {steps}; {len(self.problems)} problems"


def _each_game(
    step: str, app_ids: Iterable[int], report: Report, work: Callable[[int], bool]
) -> None:
    """Runs one step for each game, carrying on past games that fail.

    Args:
        step: The step's name, for the report and logs.
        app_ids: The games.
        report: Where to count results.
        work: Does the step for one game. Returns True if it saved something.
    """
    app_ids = list(app_ids)
    for i, app_id in enumerate(app_ids, start=1):
        try:
            if work(app_id):
                report.ok(step)
        except HttpError as exc:
            report.failed(step, app_id, exc)
        if i % PROGRESS_EVERY == 0:
            logger.info("%s: %d of %d games", step, i, len(app_ids))


def collect_ratings_and_tags(
    conn: psycopg.Connection, steam: SteamClient, app_ids: list[int], day: date, report: Report
) -> None:
    """Saves each game's store rating and swaps in its current top tags.

    Args:
        conn: An open database connection.
        steam: The Steam client.
        app_ids: The games.
        day: The snapshot day.
        report: Where to count results.
    """
    try:
        items = steam.get_store_items(app_ids)
        names = steam.get_tag_names()
    except HttpError as exc:
        report.failed("ratings", None, exc)
        return
    for item in items.values():
        if item.reviews is not None:
            store.save_snapshot(
                conn,
                item.app_id,
                day,
                {
                    "review_count": item.reviews.review_count,
                    "review_pct_positive": item.reviews.pct_positive,
                    "review_score_label": item.reviews.score_label,
                },
            )
            report.ok("ratings")
    with conn.cursor() as cur:
        store.replace_game_tags(
            cur, {a: i.tag_weights for a, i in items.items() if i.tag_weights}, names
        )
    report.ok("tags", sum(1 for i in items.values() if i.tag_weights))


def collect_prices(
    conn: psycopg.Connection, steam: SteamClient, app_ids: list[int], day: date, report: Report
) -> None:
    """Saves each game's current price and discount. Free games are saved as costing 0.

    Args:
        conn: An open database connection.
        steam: The Steam client.
        app_ids: The games.
        day: The snapshot day.
        report: Where to count results.
    """
    try:
        prices = steam.get_prices(app_ids)
    except HttpError as exc:
        report.failed("prices", None, exc)
        return
    for app_id, price in prices.items():
        values = (
            {
                "price_initial_cents": price.initial_cents,
                "price_final_cents": price.final_cents,
                "discount_pct": price.discount_pct,
                "currency": price.currency,
            }
            if price
            else {"price_initial_cents": 0, "price_final_cents": 0, "discount_pct": 0}
        )
        store.save_snapshot(conn, app_id, day, values)
        report.ok("prices")


def collect_players(
    conn: psycopg.Connection, steam: SteamClient, app_ids: list[int], day: date, report: Report
) -> None:
    """Saves how many people are playing each game right now.

    Args:
        conn: An open database connection.
        steam: The Steam client.
        app_ids: The games.
        day: The snapshot day.
        report: Where to count results.
    """

    def one(app_id: int) -> bool:
        players = steam.get_current_players(app_id)
        if players is None:
            return False
        store.save_snapshot(conn, app_id, day, {"players_current": players})
        return True

    _each_game("players", app_ids, report, one)


def collect_steamspy(
    conn: psycopg.Connection, http: HttpClient, app_ids: list[int], day: date, report: Report
) -> None:
    """Saves SteamSpy's owners, playtime, and review counts for each game.

    SteamSpy's peak players are for yesterday, so they go on yesterday's row. The history step
    that runs after this replaces them with SteamCharts' numbers when SteamCharts has the game.

    Args:
        conn: An open database connection.
        http: The shared HTTP client.
        app_ids: The games.
        day: The snapshot day.
        report: Where to count results.
    """
    yesterday = day - timedelta(days=1)

    def one(app_id: int) -> bool:
        spy = steamspy.get_app(http, app_id)
        if spy is None:
            return False
        store.save_snapshot(
            conn,
            app_id,
            day,
            {
                "owners_low": spy.owners_low,
                "owners_high": spy.owners_high,
                "playtime_avg_minutes": spy.playtime_avg_minutes,
                "playtime_median_minutes": spy.playtime_median_minutes,
                "reviews_positive": spy.reviews_positive,
                "reviews_negative": spy.reviews_negative,
            },
        )
        if spy.peak_players is not None:
            store.save_snapshot(conn, app_id, yesterday, {"players_peak": spy.peak_players})
        return True

    _each_game("steamspy", app_ids, report, one)


def collect_history(
    conn: psycopg.Connection, http: HttpClient, app_ids: list[int], day: date, report: Report
) -> None:
    """Saves each game's daily peak players for the last 30 days, from SteamCharts.

    This is what gives a new group's chart a month of history right away. Running it every
    day also keeps recent days exact, since SteamCharts counts every hour.

    Args:
        conn: An open database connection.
        http: The shared HTTP client.
        app_ids: The games.
        day: Today's snapshot day. Only days before it are saved.
        report: Where to count results.
    """

    def one(app_id: int) -> bool:
        peaks = steamcharts.daily_peaks(http, app_id, today=day)
        store.save_peaks(conn, app_id, peaks)
        return bool(peaks)

    _each_game("history", app_ids, report, one)


def collect_details(
    conn: psycopg.Connection, steam: SteamClient, app_ids: list[int], report: Report
) -> None:
    """Refreshes store details for games that are missing them or haven't been checked lately.

    Args:
        conn: An open database connection.
        steam: The Steam client.
        app_ids: The games.
        report: Where to count results.
    """

    def one(app_id: int) -> bool:
        details = steam.get_app_details(app_id)
        if details is None:
            store.mark_unavailable(conn, app_id)
            return False
        store.save_details(conn, details)
        return True

    _each_game(
        "details", store.games_due_for_details(conn, app_ids, DETAILS_MAX_AGE_DAYS), report, one
    )


def collect_reviews(
    conn: psycopg.Connection, http: HttpClient, app_ids: list[int], report: Report, limit: int
) -> None:
    """Saves the newest English reviews for the games that are due, keeping 100 per game.

    Args:
        conn: An open database connection.
        http: The shared HTTP client.
        app_ids: The games.
        report: Where to count results.
        limit: The most games to refresh this run.
    """

    def one(app_id: int) -> bool:
        reviews = community.fetch_recent_reviews(http, app_id, max_reviews=REVIEWS_PER_GAME)
        store.save_reviews(conn, reviews)
        store.prune_reviews(conn, app_id, REVIEWS_PER_GAME)
        return bool(reviews)

    due = store.games_due_for_reviews(conn, app_ids, REVIEWS_MAX_AGE_DAYS, limit)
    _each_game("reviews", due, report, one)


def run(
    conn: psycopg.Connection,
    steam: SteamClient,
    http: HttpClient,
    *,
    day: date | None = None,
    review_games: int = REVIEW_GAMES_PER_RUN,
    app_ids: list[int] | None = None,
    on_step: Callable[[str], None] | None = None,
) -> Report:
    """Runs every step for every game in a group (or just the games given).

    Args:
        conn: An open database connection.
        steam: The Steam client.
        http: The shared HTTP client (for SteamSpy and reviews).
        day: The snapshot day. Defaults to today in UTC.
        review_games: The most games to refresh reviews for. 0 skips reviews.
        app_ids: Only collect these games. Defaults to every game in any group.
        on_step: Called with each step's name ("ratings", "prices", "players", "steamspy",
            "history", "details", "reviews") as it starts, so a caller can show progress.

    Returns:
        What happened.

    Raises:
        psycopg.Error: If the database stops working partway through.
    """
    day = day or store.utc_today()
    app_ids = store.tracked_games(conn) if app_ids is None else app_ids
    report = Report(games=len(app_ids))
    if not app_ids:
        logger.info("No groups yet, so there's nothing to collect. Make a group in the app first.")
        return report
    logger.info("Collecting %s for %d games", day.isoformat(), len(app_ids))
    step = on_step or (lambda name: None)
    step("ratings")
    collect_ratings_and_tags(conn, steam, app_ids, day, report)
    step("prices")
    collect_prices(conn, steam, app_ids, day, report)
    step("players")
    collect_players(conn, steam, app_ids, day, report)
    step("steamspy")
    collect_steamspy(conn, http, app_ids, day, report)
    step("history")
    collect_history(conn, http, app_ids, day, report)
    step("details")
    collect_details(conn, steam, app_ids, report)
    if review_games > 0:
        step("reviews")
        collect_reviews(conn, http, app_ids, report, review_games)
    return report
