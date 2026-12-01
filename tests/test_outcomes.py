"""Tests for first-year review counts and summing them up."""

from datetime import date

import pytest

from collector import outcomes
from collector.outcomes import Outcome
from collector.steam import ReviewHistogram, ReviewRollup, SteamClient


def histogram(start, rollup_type, *rollups):
    """Makes a ReviewHistogram for tests.

    Args:
        start: The launch date.
        rollup_type: "month" or "week".
        *rollups: (start date, positive, negative) for each stretch.

    Returns:
        The histogram.
    """
    return ReviewHistogram(start, rollup_type, tuple(ReviewRollup(*r) for r in rollups))


def outcome(*monthly, launch=date(2020, 1, 1)):
    """Makes an Outcome from reviews per month (not running totals), padded to 12 months.

    Args:
        *monthly: Reviews in months 1, 2, 3 and so on.
        launch: The launch date.

    Returns:
        The outcome.
    """
    padded = [*monthly, *[0] * (12 - len(monthly))]
    totals, running = [], 0
    for count in padded:
        running += count
        totals.append(running)
    return Outcome(launch, tuple(totals))


def test_calendar_months_count_from_the_launch_month():
    result = outcomes.outcome_from_histogram(
        histogram(
            date(2024, 1, 20),
            "month",
            (date(2023, 12, 1), 50, 0),  # Before launch: ignored.
            (date(2024, 1, 1), 8, 2),  # The launch month is month 1.
            (date(2024, 3, 1), 4, 1),  # February had no reviews, so Steam left it out.
            (date(2024, 12, 1), 1, 0),  # Month 12.
            (date(2025, 1, 1), 100, 0),  # Month 13: past the first year.
        )
    )
    assert result.launch_date == date(2024, 1, 20)
    assert result.reviews_by_month == (10, 10, 15, 15, 15, 15, 15, 15, 15, 15, 15, 16)
    assert result.year_one == 16


def test_weeks_go_in_the_month_they_start_in():
    result = outcomes.outcome_from_histogram(
        histogram(
            date(2024, 1, 20),
            "week",
            (date(2024, 1, 20), 5, 2),
            (date(2024, 2, 17), 1, 0),  # 28 days in: still month 1.
            (date(2024, 2, 24), 2, 0),  # 35 days in: month 2.
            (date(2025, 1, 25), 9, 0),  # 371 days in: past the first year.
        )
    )
    assert result.reviews_by_month[:3] == (8, 10, 10)
    assert result.year_one == 10


def test_no_graph_or_no_reviews():
    assert outcomes.outcome_from_histogram(None) is None
    assert outcomes.outcome_from_histogram(histogram(None, "week")) is None
    empty = outcomes.outcome_from_histogram(histogram(date(2024, 1, 1), "week"))
    assert empty.reviews_by_month == (0,) * 12


def test_real_monthly_graph(fake_http, fixture_json):
    graph = SteamClient(
        fake_http(fixture_json("appreviewhistogram_646570_monthly.json"))
    ).get_review_histogram(646570)
    result = outcomes.outcome_from_histogram(graph)
    assert result.launch_date == date(2017, 11, 15)
    assert result.reviews_by_month[:3] == (89, 89 + 1021, 89 + 1021 + 2836)
    assert list(result.reviews_by_month) == sorted(result.reviews_by_month)


def test_is_full_year():
    launched = outcome(launch=date(2024, 1, 1))
    assert launched.is_full_year(date(2024, 12, 31)) is True  # 365 days, 2024 is a leap year.
    assert launched.is_full_year(date(2024, 12, 30)) is False


def test_reviews_at_draws_a_line_within_a_month():
    game = outcome(10, 10, 10)
    assert outcomes.reviews_at(game, 0) == 0
    assert outcomes.reviews_at(game, 0.5) == 5
    assert outcomes.reviews_at(game, 1) == 10
    assert outcomes.reviews_at(game, 2.5) == 25
    assert outcomes.reviews_at(game, 12) == 30
    assert outcomes.reviews_at(game, 40) == 30
    assert outcomes.reviews_at(game, -1) == 0


def test_percentile():
    assert outcomes.percentile([4, 1, 3, 2], 50) == 2.5
    assert outcomes.percentile([1, 2, 3, 4], 25) == 1.75
    assert outcomes.percentile([7], 75) == 7
    with pytest.raises(ValueError):
        outcomes.percentile([], 50)


def test_summarize():
    summary = outcomes.summarize([0, 50, 100, 1000, 20000])
    assert summary.count == 5
    assert summary.median == 100
    assert (summary.p25, summary.p75) == (50, 1000)
    assert summary.share_over == ((100, 0.6), (1000, 0.4), (10000, 0.2))
    assert outcomes.summarize([]) is None


def test_curve_has_a_point_per_month():
    points = outcomes.curve([outcome(10), outcome(30), outcome(20)])
    assert len(points) == 12
    assert (points[0].month, points[0].p25, points[0].median, points[0].p75) == (1, 15, 20, 25)
    assert points[11].median == 20


def test_pace_compares_at_the_same_age():
    slow, medium, fast = outcome(1, 1, 1), outcome(10, 10, 10), outcome(100, 100, 100)
    result = outcomes.pace(reviews=20, age_months=2, outcomes=[slow, medium, fast])
    assert result.age_months == 2
    # Ahead of the slow game (2 by then), tied with the medium one (20), behind the fast one.
    assert result.ahead_of_pct == 50
    assert result.similar_start.count == 3  # Fewer games than NEAREST_FOR_PACE: all of them.
    assert len(result.curve) == 12


def test_pace_counts_ties_as_half_and_caps_the_age():
    result = outcomes.pace(reviews=10, age_months=30, outcomes=[outcome(10), outcome(10)])
    assert result.age_months == 12
    assert result.ahead_of_pct == 50


def test_pace_picks_the_games_with_the_closest_start(monkeypatch):
    monkeypatch.setattr(outcomes, "NEAREST_FOR_PACE", 2)
    games = [outcome(1), outcome(90), outcome(110), outcome(5000)]
    result = outcomes.pace(reviews=100, age_months=1, outcomes=games)
    assert result.similar_start.count == 2
    assert result.similar_start.median == 100  # The 90 and 110 games.


def test_pace_with_no_games():
    assert outcomes.pace(10, 3, []) is None


def test_base_forecast_uses_what_similar_games_had():
    games = [outcome(10, 10), outcome(20, 20), outcome(30, 30)]
    forecasts = outcomes.base_forecast(games)
    assert [f.month for f in forecasts] == [1, 3, 6, 12]
    first = forecasts[0]
    assert (first.low, first.mid, first.high, first.method) == (15, 20, 25, "similar games")
    assert (forecasts[3].low, forecasts[3].mid, forecasts[3].high) == (30, 40, 50)
    assert outcomes.base_forecast([]) == ()


def test_growth_forecast_grows_this_games_reviews_like_similar_games_grew():
    # Every similar game doubles between month 1 and month 3, then stays flat.
    games = [outcome(10, 5, 5), outcome(100, 50, 50), outcome(40, 20, 20)]
    forecasts = outcomes.growth_forecast(reviews=1000, age_months=1, outcomes=games)
    assert [f.month for f in forecasts] == [3, 6, 12]  # Month 1 has already passed.
    assert all((f.low, f.mid, f.high, f.method) == (2000, 2000, 2000, "growth") for f in forecasts)


def test_growth_forecast_falls_back_when_there_is_too_little_to_grow_from():
    games = [outcome(10, 10), outcome(20, 20), outcome(30, 30)]
    # Only 2 reviews so far: too few to multiply, so it uses what similar games had.
    forecast = outcomes.growth_forecast(reviews=2, age_months=0.5, outcomes=games)[0]
    assert (forecast.month, forecast.mid, forecast.method) == (1, 20, "similar games")
    # Never below today's count.
    big = outcomes.growth_forecast(reviews=4, age_months=2.5, outcomes=[outcome(1), outcome(2)])
    assert big[0].low == 4
    assert outcomes.growth_forecast(10, 2, []) == ()


def test_actual_reviews_only_for_points_that_have_passed():
    game = outcome(10, 10, 10, launch=date(2026, 1, 1))
    real = outcomes.actual_reviews(game, date(2026, 4, 15))  # About 3.4 months in.
    assert real == {1: 10, 3: 30, 6: None, 12: None}


def test_launch_forecast_grows_the_launch_week_like_similar_games_grew():
    # Similar games doubled, tripled and quadrupled from month 1 to month 3, then stayed flat.
    games = [outcome(10, 10), outcome(10, 20), outcome(10, 30), outcome(2, 100)]  # Last: too few.
    forecasts = outcomes.launch_forecast((100, 200, 300), games)
    assert [f.month for f in forecasts] == [1, 3, 6, 12]
    first, third = forecasts[0], forecasts[1]
    # Month 1 is the launch week times 1.4; growth from month 1 to itself is 1.
    assert (first.low, first.mid, first.high, first.method) == (140, 280, 420, "followers")
    # Low pairs the low launch week with slow growth (2.5x); high pairs high with fast (3.5x).
    assert (third.low, third.mid, third.high) == (350, 840, 1470)


def test_launch_forecast_needs_enough_games_to_measure_growth():
    assert outcomes.launch_forecast((100, 200, 300), [outcome(10, 10), outcome(1, 1)]) == ()
