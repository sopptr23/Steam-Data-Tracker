"""Gets each game's daily peak players for the last 30 days from SteamCharts.

SteamCharts (steamcharts.com) isn't run by Steam. For every game it keeps the player count once
an hour for the last 30 days, and one number per month before that. We turn the hourly counts
into one peak per day, so a new group's players chart has a month of history right away.

Only whole days count: today is still going, and the first day of the 30-day window usually
starts partway through, so days with fewer than MIN_HOURS hourly counts are skipped.

Typical usage example:

  peaks = daily_peaks(HttpClient(), 646570, today=date(2026, 11, 30))
  # {date(2026, 11, 28): 8920, date(2026, 11, 29): 8428, ...}
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime

from collector.http_client import HttpClient, HttpError

logger = logging.getLogger(__name__)

STEAMCHARTS_URL = "https://steamcharts.com/app/{app_id}/chart-data.json"
MIN_HOURS = 22  # A day needs this many hourly counts (out of 24) to be treated as whole.


def peaks_by_day(points: list[list[float]], today: date) -> dict[date, int]:
    """Turns SteamCharts' [time, players] points into one peak per whole day.

    Args:
        points: [milliseconds since 1970 (UTC), players] pairs.
        today: Today's UTC date. Today is left out, since it isn't over yet.

    Returns:
        Day (UTC) to the most players seen that day, for days with at least MIN_HOURS counts.
    """
    hours: dict[date, list[int]] = {}
    for point in points:
        if len(point) < 2 or point[1] is None:
            continue
        day = datetime.fromtimestamp(point[0] / 1000, UTC).date()
        if day < today:
            hours.setdefault(day, []).append(int(point[1]))
    return {day: max(counts) for day, counts in sorted(hours.items()) if len(counts) >= MIN_HOURS}


def daily_peaks(http: HttpClient, app_id: int, today: date) -> dict[date, int]:
    """Gets a game's daily peak players for the last 30 days or so.

    Args:
        http: The shared HttpClient.
        app_id: Steam app ID.
        today: Today's UTC date.

    Returns:
        Day to peak players. Empty if SteamCharts doesn't track the game.

    Raises:
        HttpError: If the request failed for a reason other than "not tracked".
    """
    try:
        data = http.get_json(STEAMCHARTS_URL.format(app_id=app_id))
    except HttpError as exc:
        if exc.status == 404:
            logger.info("SteamCharts doesn't track app %d", app_id)
            return {}
        raise
    if not isinstance(data, list):
        return {}
    return peaks_by_day(data, today)
