"""Tests for turning SteamCharts' hourly player counts into daily peaks."""

from datetime import UTC, date, datetime

from collector import steamcharts
from collector.http_client import HttpError

TODAY = date(2026, 11, 30)  # The fixture was saved on this day.


def ms(day, hour):
    """Gets the SteamCharts timestamp (milliseconds) for an hour of a day.

    Args:
        day: The date.
        hour: Hour of the day, 0 to 23.

    Returns:
        Milliseconds since 1970, UTC.
    """
    return int(datetime(day.year, day.month, day.day, hour, tzinfo=UTC).timestamp() * 1000)


def test_saved_response_gives_whole_days_only(fake_http, fixture_json):
    peaks = steamcharts.daily_peaks(
        fake_http(fixture_json("steamcharts_646570.json")), 646570, TODAY
    )
    # Nov 27 has only 20 hourly counts (the window starts partway through it), Nov 30 is today,
    # and the old monthly points are one per month, so only Nov 28 and 29 count.
    assert peaks == {date(2026, 11, 28): 8920, date(2026, 11, 29): 8428}


def test_peak_is_the_biggest_hourly_count():
    day = date(2026, 11, 20)
    points = [[ms(day, h), 100 + h] for h in range(24)]
    assert steamcharts.peaks_by_day(points, TODAY) == {day: 123}


def test_days_missing_hours_are_skipped():
    day = date(2026, 11, 20)
    points = [[ms(day, h), 5] for h in range(steamcharts.MIN_HOURS - 1)]
    assert steamcharts.peaks_by_day(points, TODAY) == {}


def test_bad_points_are_ignored():
    day = date(2026, 11, 20)
    points = [[ms(day, h), 7] for h in range(24)] + [[ms(day, 1), None], [ms(day, 2)]]
    assert steamcharts.peaks_by_day(points, TODAY) == {day: 7}


def test_games_steamcharts_doesnt_track(fake_http):
    assert steamcharts.daily_peaks(fake_http(HttpError("not found", 404)), 1, TODAY) == {}
    assert steamcharts.daily_peaks(fake_http({"error": "nope"}), 1, TODAY) == {}
