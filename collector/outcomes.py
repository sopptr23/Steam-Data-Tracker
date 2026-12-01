"""Works out how many reviews games got in their first year, and sums that up for a set of games.

Reviews stand in for sales here. Steam doesn't publish sales, but the number of reviews tracks
them roughly. The counts come from the store's review graph (SteamClient.get_review_histogram),
which covers every language. Months are counted from the launch month: month 1 is the calendar
month the game came out in (so it's usually a partial month), and "first year" means months 1 to
12. For games Steam splits into weeks, a week goes in the month it starts in, counted in 30.4-day
steps from launch. It's a rough count, good enough for comparing games with each other.

Typical usage example:

  outcome = outcome_from_histogram(steam.get_review_histogram(646570))
  summary = summarize([outcome.year_one for outcome in outcomes])
  print(summary.median, summary.share_over)
"""

from __future__ import annotations

import itertools
import logging
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

import psycopg

from collector.steam import ReviewHistogram

logger = logging.getLogger(__name__)

MONTHS = 12
DAYS_PER_MONTH = 365.25 / MONTHS
FULL_YEAR_DAYS = 365
THRESHOLDS = (100, 1_000, 10_000)  # Review counts worth reporting "how many games got past".
NEAREST_FOR_PACE = 10  # How many games with the closest start to look at for a released game.


@dataclass(frozen=True)
class Outcome:
    """A game's reviews over its first 12 months.

    Attributes:
        launch_date: First day reviews could be posted (Early Access counts).
        reviews_by_month: Running total of reviews by the end of months 1 to 12.
    """

    launch_date: date
    reviews_by_month: tuple[int, ...]

    @property
    def year_one(self) -> int:
        """Reviews in the first 12 months (or so far, for a game less than a year old)."""
        return self.reviews_by_month[-1]

    def is_full_year(self, today: date) -> bool:
        """Checks whether the game has been out a whole year, so its numbers won't change.

        Args:
            today: Today's date.

        Returns:
            True if it launched at least a year before ``today``.
        """
        return self.launch_date <= today - timedelta(days=FULL_YEAR_DAYS)


@dataclass(frozen=True)
class Summary:
    """How a set of games did in their first year.

    Attributes:
        count: How many games.
        median: The middle first-year review count.
        p25: A quarter of the games got fewer reviews than this.
        p75: A quarter of the games got more reviews than this.
        share_over: (threshold, share) pairs: the share of games, from 0 to 1, that got at
            least that many reviews.
    """

    count: int
    median: float
    p25: float
    p75: float
    share_over: tuple[tuple[int, float], ...]


@dataclass(frozen=True)
class CurvePoint:
    """Where similar games were after a given number of months.

    Attributes:
        month: Months since launch, 1 to 12.
        p25: A quarter of the games had fewer reviews than this by then.
        median: The middle running total.
        p75: A quarter of the games had more reviews than this by then.
    """

    month: int
    p25: float
    median: float
    p75: float


@dataclass(frozen=True)
class Pace:
    """How a released game's reviews so far compare with similar games at the same age.

    Attributes:
        age_months: How long the game has been out, in months (at most 12).
        reviews: Its reviews so far (or in its first year, if it's older than that).
        ahead_of_pct: The share of similar games, from 0 to 100, that had fewer reviews at the
            same age. Ties count as half.
        similar_start: First-year summary of the similar games whose review count at that age
            was closest to this game's.
        curve: Where the similar games were after each month, for the chart.
    """

    age_months: float
    reviews: int
    ahead_of_pct: float
    similar_start: Summary | None
    curve: tuple[CurvePoint, ...]


def months_between(start: date, end: date) -> float:
    """Measures the time between two dates in months.

    Args:
        start: The earlier date.
        end: The later date.

    Returns:
        The number of months, with a fraction. Negative if ``end`` is before ``start``.
    """
    return (end - start).days / DAYS_PER_MONTH


def _month_index(rollup_start: date, launch: date, rollup_type: str) -> int:
    """Works out which month after launch a stretch of reviews belongs to.

    Args:
        rollup_start: First day of the stretch.
        launch: The launch date.
        rollup_type: "month" (calendar months) or "week".

    Returns:
        0 for the launch month, 1 for the next one, and so on. Negative if it's before launch.
    """
    if rollup_type == "week":
        return math.floor(months_between(launch, rollup_start))
    return (rollup_start.year - launch.year) * MONTHS + rollup_start.month - launch.month


def outcome_from_histogram(histogram: ReviewHistogram | None) -> Outcome | None:
    """Adds up a game's reviews for each of its first 12 months.

    Args:
        histogram: The game's review graph.

    Returns:
        The outcome, or None if there's no graph or no launch date. A game with no reviews gets
        all zeros.
    """
    if histogram is None or histogram.start_date is None:
        return None
    per_month = [0] * MONTHS
    for rollup in histogram.rollups:
        index = _month_index(rollup.start, histogram.start_date, histogram.rollup_type)
        if 0 <= index < MONTHS:
            per_month[index] += rollup.up + rollup.down
    return Outcome(histogram.start_date, tuple(itertools.accumulate(per_month)))


def reviews_at(outcome: Outcome, age_months: float) -> float:
    """Estimates how many reviews a game had at a given age, drawing a straight line within a month.

    Args:
        outcome: The game's first-year reviews.
        age_months: The age in months. Clamped to 0 to 12.

    Returns:
        The estimated running total at that age.
    """
    totals = (0, *outcome.reviews_by_month)  # totals[k] is the count at the end of month k.
    age = min(max(age_months, 0.0), float(MONTHS))
    whole = int(age)
    if whole >= MONTHS:
        return float(totals[MONTHS])
    return totals[whole] + (totals[whole + 1] - totals[whole]) * (age - whole)


def percentile(values: Sequence[float], pct: float) -> float:
    """Finds the value that ``pct`` percent of the values are below, drawing lines between them.

    Args:
        values: The numbers. Must not be empty.
        pct: From 0 to 100.

    Returns:
        The percentile.

    Raises:
        ValueError: If there are no values.
    """
    if not values:
        raise ValueError("Need at least one value.")
    ordered = sorted(values)
    position = (len(ordered) - 1) * pct / 100
    low = math.floor(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def summarize(values: Sequence[float], thresholds: Iterable[int] = THRESHOLDS) -> Summary | None:
    """Sums up first-year review counts for a set of games.

    Args:
        values: One first-year review count per game.
        thresholds: Review counts to report the share of games at or above.

    Returns:
        The summary, or None if there are no games.
    """
    if not values:
        return None
    return Summary(
        count=len(values),
        median=percentile(values, 50),
        p25=percentile(values, 25),
        p75=percentile(values, 75),
        share_over=tuple(
            (threshold, sum(1 for v in values if v >= threshold) / len(values))
            for threshold in thresholds
        ),
    )


def curve(outcomes: Sequence[Outcome]) -> tuple[CurvePoint, ...]:
    """Works out where a set of games were after each of their first 12 months.

    Args:
        outcomes: The games' first-year reviews. Must not be empty.

    Returns:
        One point per month, 1 to 12.
    """
    points = []
    for month in range(1, MONTHS + 1):
        totals = [outcome.reviews_by_month[month - 1] for outcome in outcomes]
        points.append(
            CurvePoint(
                month, percentile(totals, 25), percentile(totals, 50), percentile(totals, 75)
            )
        )
    return tuple(points)


def pace(reviews: int, age_months: float, outcomes: Sequence[Outcome]) -> Pace | None:
    """Compares a released game's reviews so far with similar games at the same age.

    Args:
        reviews: The game's reviews so far.
        age_months: How long it has been out. Anything past 12 counts as 12.
        outcomes: The similar games' first-year reviews.

    Returns:
        The comparison, or None if there are no similar games.
    """
    if not outcomes:
        return None
    age = min(age_months, float(MONTHS))
    at_age = [reviews_at(outcome, age) for outcome in outcomes]
    fewer = sum(1 for v in at_age if v < reviews) + 0.5 * sum(1 for v in at_age if v == reviews)
    # Closeness is measured on a log scale, so 10 vs 20 reviews counts as far apart as
    # 1,000 vs 2,000.
    closest = sorted(
        range(len(outcomes)), key=lambda i: (abs(math.log1p(at_age[i]) - math.log1p(reviews)), i)
    )[:NEAREST_FOR_PACE]
    return Pace(
        age_months=round(age, 1),
        reviews=reviews,
        ahead_of_pct=round(100 * fewer / len(outcomes), 1),
        similar_start=summarize([outcomes[i].year_one for i in closest]),
        curve=curve(outcomes),
    )


def load_outcomes(conn: psycopg.Connection, app_ids: Iterable[int]) -> dict[int, Outcome]:
    """Gets saved first-year reviews for some games.

    Args:
        conn: Database connection.
        app_ids: Steam app IDs.

    Returns:
        App ID to outcome, for the games that are saved.
    """
    rows = conn.execute(
        "SELECT app_id, launch_date, reviews_by_month FROM launch_outcomes WHERE app_id = ANY(%s)",
        (list(app_ids),),
    ).fetchall()
    return {app_id: Outcome(launch, tuple(totals)) for app_id, launch, totals in rows}


def save_outcome(conn: psycopg.Connection, app_id: int, outcome: Outcome) -> None:
    """Saves (or replaces) a game's first-year reviews.

    Args:
        conn: Database connection.
        app_id: Steam app ID.
        outcome: Its first-year reviews.
    """
    conn.execute(
        """
        INSERT INTO launch_outcomes (app_id, launch_date, reviews_by_month)
        VALUES (%s, %s, %s)
        ON CONFLICT (app_id) DO UPDATE
        SET launch_date = EXCLUDED.launch_date,
            reviews_by_month = EXCLUDED.reviews_by_month,
            fetched_at = now()
        """,
        (app_id, outcome.launch_date, list(outcome.reviews_by_month)),
    )


HORIZONS = (1, 3, 6, 12)  # Months after launch that a check makes a forecast for.
MIN_GROWTH_BASE = 5  # Fewer reviews than this at the same age makes growth too jumpy to use.
MIN_GROWTH_GAMES = 3  # Growth forecasts need at least this many similar games to go on.


@dataclass(frozen=True)
class Forecast:
    """A guess at a game's running review total some months after launch.

    Attributes:
        month: Months after launch (one of HORIZONS).
        low: The low end: a quarter of the similar games point below this.
        mid: The most likely total (what the middle similar game points to).
        high: The high end: a quarter of the similar games point above this.
        method: "growth" (this game's reviews so far, grown the way similar games grew from
            the same age), "followers" (a launch-week guess from followers and wishlist rank,
            grown the way similar games grew), or "similar games" (what similar games had at
            that point).
    """

    month: int
    low: int
    mid: int
    high: int
    method: str


def _band(values: Sequence[float]) -> tuple[int, int, int]:
    """Gets the 25th, 50th and 75th percentiles, rounded to whole reviews.

    Args:
        values: The numbers. Must not be empty.

    Returns:
        (low, middle, high).
    """
    return (
        round(percentile(values, 25)),
        round(percentile(values, 50)),
        round(percentile(values, 75)),
    )


def base_forecast(outcomes: Sequence[Outcome]) -> tuple[Forecast, ...]:
    """Forecasts a game that isn't out yet: what similar games had at each point after launch.

    Args:
        outcomes: The similar games' first-year reviews.

    Returns:
        One forecast per month in HORIZONS, or none if there are no similar games.
    """
    if not outcomes:
        return ()
    return tuple(
        Forecast(month, *_band([o.reviews_by_month[month - 1] for o in outcomes]), "similar games")
        for month in HORIZONS
    )


def _growth_one(
    reviews: int, age_months: float, month: int, outcomes: Sequence[Outcome]
) -> Forecast | None:
    """Forecasts one point in time for a game that's already out.

    Args:
        reviews: The game's reviews so far.
        age_months: How long it has been out.
        month: The point to forecast, in months after launch.
        outcomes: The similar games' first-year reviews.

    Returns:
        The forecast, or None if there are no similar games.
    """
    ratios = [
        reviews_at(o, month) / reviews_at(o, age_months)
        for o in outcomes
        if reviews_at(o, age_months) >= MIN_GROWTH_BASE
    ]
    if reviews >= MIN_GROWTH_BASE and len(ratios) >= MIN_GROWTH_GAMES:
        low, mid, high = (round(reviews * percentile(ratios, pct)) for pct in (25, 50, 75))
        return Forecast(month, low, mid, high, "growth")
    if not outcomes:
        return None
    # Too few reviews to grow from, so fall back on what similar games had. A running total
    # never goes down, so nothing is forecast below today's count.
    low, mid, high = _band([o.reviews_by_month[month - 1] for o in outcomes])
    return Forecast(
        month, max(low, reviews), max(mid, reviews), max(high, reviews), "similar games"
    )


def growth_forecast(
    reviews: int, age_months: float, outcomes: Sequence[Outcome]
) -> tuple[Forecast, ...]:
    """Forecasts a released game's reviews for the points after launch that are still ahead.

    Growth is used instead of the similar games' own totals, so a hit is forecast like a hit:
    if similar games had 3 times as many reviews at month 6 as at this game's age, this game is
    forecast to have about 3 times its reviews so far.

    Args:
        reviews: The game's reviews so far.
        age_months: How long it has been out.
        outcomes: The similar games' first-year reviews.

    Returns:
        One forecast per month in HORIZONS that's still ahead of ``age_months``.
    """
    ahead = (_growth_one(reviews, age_months, m, outcomes) for m in HORIZONS if m > age_months)
    return tuple(forecast for forecast in ahead if forecast is not None)


# Recent games got about 1.4 times their launch week's reviews by the end of month 1 (middle
# half 1.24 to 1.49). Measured on 16 games from the catalog, launched in the past year, whose
# review graph Steam splits into weeks.
FIRST_MONTH_PER_LAUNCH_WEEK = 1.4


def _growth_from_month_one(outcomes: Sequence[Outcome], month: int) -> list[float]:
    """Gets how much each similar game grew from the end of month 1 to the end of ``month``.

    Args:
        outcomes: The similar games' first-year reviews.
        month: The later month.

    Returns:
        One ratio per game that had at least MIN_GROWTH_BASE reviews after month 1.
    """
    return [
        o.reviews_by_month[month - 1] / o.reviews_by_month[0]
        for o in outcomes
        if o.reviews_by_month[0] >= MIN_GROWTH_BASE
    ]


def can_grow(outcomes: Sequence[Outcome]) -> bool:
    """Checks whether enough games had reviews after month 1 to measure growth from.

    Args:
        outcomes: First-year reviews of some games.

    Returns:
        True if launch_forecast() can use them.
    """
    return len(_growth_from_month_one(outcomes, HORIZONS[-1])) >= MIN_GROWTH_GAMES


def load_all_outcomes(conn: psycopg.Connection, limit: int = 5000) -> list[Outcome]:
    """Gets every saved game's first-year reviews, for when similar games are too few.

    Args:
        conn: Database connection.
        limit: The most to load.

    Returns:
        The outcomes, newest saved first.
    """
    rows = conn.execute(
        "SELECT launch_date, reviews_by_month FROM launch_outcomes "
        "ORDER BY fetched_at DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [Outcome(launch, tuple(totals)) for launch, totals in rows]


def launch_forecast(
    launch_week: tuple[int, int, int], outcomes: Sequence[Outcome]
) -> tuple[Forecast, ...]:
    """Forecasts a game that isn't out yet from its launch-week guess and similar games' growth.

    The launch week (from followers and wishlist rank) sets how big the game starts. Month 1 is
    that times FIRST_MONTH_PER_LAUNCH_WEEK. After that, the game grows the way similar games
    grew after their first month. The low end pairs the low launch guess with slow growth, and
    the high end the high guess with fast growth.

    Args:
        launch_week: Launch-week reviews as (low, likely, high).
        outcomes: The similar games' first-year reviews.

    Returns:
        One forecast per month in HORIZONS, or none if fewer than MIN_GROWTH_GAMES similar
        games had enough reviews after month 1 to measure growth from.
    """
    month_one = [week * FIRST_MONTH_PER_LAUNCH_WEEK for week in launch_week]
    forecasts = []
    for month in HORIZONS:
        ratios = _growth_from_month_one(outcomes, month)
        if len(ratios) < MIN_GROWTH_GAMES:
            return ()
        growth = [percentile(ratios, pct) for pct in (25, 50, 75)]
        low, mid, high = (
            round(start * grow) for start, grow in zip(month_one, growth, strict=True)
        )
        forecasts.append(Forecast(month, low, mid, high, "followers"))
    return tuple(forecasts)


def at_least(forecasts: Sequence[Forecast], reviews: int) -> tuple[Forecast, ...]:
    """Raises forecasts to a game's reviews so far, since a running total never goes down.

    Args:
        forecasts: The forecasts.
        reviews: The game's reviews so far.

    Returns:
        The forecasts, with low, likely and high each at least ``reviews``.
    """
    return tuple(
        Forecast(f.month, max(f.low, reviews), max(f.mid, reviews), max(f.high, reviews), f.method)
        for f in forecasts
    )


def actual_reviews(outcome: Outcome, today: date) -> dict[int, int | None]:
    """Gets a game's real running total at each forecast point that has passed.

    Args:
        outcome: The game's reviews by month, as of now.
        today: Today's date.

    Returns:
        Month (from HORIZONS) to the real total, or None for points that haven't come yet.
    """
    age = months_between(outcome.launch_date, today)
    return {m: outcome.reviews_by_month[m - 1] if age >= m else None for m in HORIZONS}
