"""Tests for the group page numbers and the CSV export (no database needed)."""

import csv
import io
from datetime import date

from collector import dashboard
from collector.dashboard import GameRow


def game(app_id, **kwargs):
    """Makes a GameRow for tests, with everything else left empty.

    Args:
        app_id: Steam app ID.
        **kwargs: Fields to set.

    Returns:
        The GameRow.
    """
    values = {f: None for f in dashboard.EXPORT_COLUMNS}
    values.update(app_id=app_id, name=f"Game {app_id}", is_seed=False)
    values.update(kwargs)
    return GameRow(**values)


def test_compute_stats_from_games_and_series():
    games = [
        game(1, is_seed=True, rating_pct=90, price_cents=2000, discount_pct=0),
        game(2, rating_pct=80, price_cents=1000, discount_pct=25),
        game(3, rating_pct=None, price_cents=None),
    ]
    series = [(date(2026, 11, 21), 1000), (date(2026, 11, 27), 1100), (date(2026, 11, 28), 1200)]
    stats = dashboard.compute_stats(games, series)

    assert stats.peak_players == 1200
    assert stats.peak_change_pct == 20.0  # Against Nov 21, a week before the latest day.
    assert stats.avg_rating_pct == 85
    assert stats.avg_price_cents == 1500
    assert stats.on_sale == 1
    assert (stats.games_tracked, stats.seeds) == (3, 1)


def test_compute_stats_without_daily_numbers():
    stats = dashboard.compute_stats([game(1)], [])
    assert stats.peak_players is None
    assert stats.peak_change_pct is None
    assert stats.avg_rating_pct is None
    assert stats.avg_price_cents is None


def test_compute_stats_without_a_week_old_day():
    stats = dashboard.compute_stats([], [(date(2026, 11, 28), 500)])
    assert stats.peak_players == 500
    assert stats.peak_change_pct is None


def test_game_row_hides_recent_rating_with_too_few_reviews():
    row = (1, "A", False, 80.5, 100, 90, 1000, 1999, 0, "USD", 70, 3, None, None, None, None)
    assert dashboard._game_row(row).recent_pct is None
    enough = row[:11] + (dashboard.MIN_RECENT_REVIEWS,) + row[12:]
    assert dashboard._game_row(enough).recent_pct == 70


def test_game_row_cleans_values():
    row = (
        1,
        "A",
        True,
        80.5,
        None,
        None,
        None,
        None,
        None,
        "USD",
        None,
        0,
        5,
        10,
        300,
        date(2024, 2, 20),
    )
    result = dashboard._game_row(row)
    assert result.similarity_pct == 80.5
    assert result.currency == "USD"
    assert result.release_date == "2024-02-20"


def test_games_csv_has_a_header_and_blank_missing_numbers():
    text = dashboard.games_csv([game(1, name="Slay the Spire", similarity_pct=87.0), game(2)])
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == list(dashboard.EXPORT_COLUMNS)
    assert rows[1][:4] == ["1", "Slay the Spire", "False", "87.0"]
    assert rows[2][3] == ""
    assert len(rows) == 3


def test_games_csv_quotes_names_with_commas():
    text = dashboard.games_csv([game(1, name='Card, "Deluxe" Edition')])
    assert list(csv.reader(io.StringIO(text)))[1][1] == 'Card, "Deluxe" Edition'
