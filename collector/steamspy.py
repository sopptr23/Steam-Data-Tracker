"""Gets yesterday's peak players, owner estimates, playtime, and review counts from SteamSpy.

SteamSpy isn't run by Steam. Its numbers are estimates and update about once a day. It only
allows 1 request per second, and the shared HttpClient makes sure we stick to that.

Typical usage example:

  app = get_app(HttpClient(), 646570)
  if app is not None:
      owners = (app.owners_low, app.owners_high)
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from collector.http_client import HttpClient

logger = logging.getLogger(__name__)

STEAMSPY_URL = "https://steamspy.com/api.php"
_OWNERS = re.compile(r"^\s*([\d,]+)\s*\.\.\s*([\d,]+)\s*$")


@dataclass(frozen=True)
class SteamSpyApp:
    """SteamSpy's numbers for one app. Any of them can be None if SteamSpy doesn't have it.

    Attributes:
        app_id: Steam app ID.
        peak_players: Most players at once yesterday (SteamSpy's "ccu").
        owners_low: Low end of the estimated number of owners.
        owners_high: High end of the estimated number of owners.
        playtime_avg_minutes: Average total playtime per owner, in minutes.
        playtime_median_minutes: Median total playtime per owner, in minutes.
        reviews_positive: Total number of positive reviews.
        reviews_negative: Total number of negative reviews.
    """

    app_id: int
    peak_players: int | None
    owners_low: int | None
    owners_high: int | None
    playtime_avg_minutes: int | None
    playtime_median_minutes: int | None
    reviews_positive: int | None
    reviews_negative: int | None


def parse_owners(text: str) -> tuple[int | None, int | None]:
    """Turns an owner range like ``"5,000,000 .. 10,000,000"`` into two numbers.

    Args:
        text: The owners text from SteamSpy.

    Returns:
        A (low, high) pair, or (None, None) if the text isn't a range.
    """
    match = _OWNERS.match(text or "")
    if not match:
        return None, None
    return int(match.group(1).replace(",", "")), int(match.group(2).replace(",", ""))


def _int_or_none(value: Any) -> int | None:  # noqa: ANN401 - raw JSON value
    """Turns a value from the JSON into an int if it can.

    Args:
        value: A number, a string with a number in it, or anything else.

    Returns:
        The number, or None if it isn't one.
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def get_app(http: HttpClient, app_id: int) -> SteamSpyApp | None:
    """Gets SteamSpy's numbers for one app.

    Args:
        http: The shared HttpClient.
        app_id: Steam app ID.

    Returns:
        The numbers, or None if SteamSpy doesn't know about this app.

    Raises:
        HttpError: If the request failed.
    """
    data = http.get_json(STEAMSPY_URL, {"request": "appdetails", "appid": app_id})
    if not data or not data.get("name"):
        logger.info("SteamSpy has no data for app %d", app_id)
        return None
    owners_low, owners_high = parse_owners(str(data.get("owners", "")))
    return SteamSpyApp(
        app_id=app_id,
        peak_players=_int_or_none(data.get("ccu")),
        owners_low=owners_low,
        owners_high=owners_high,
        playtime_avg_minutes=_int_or_none(data.get("average_forever")),
        playtime_median_minutes=_int_or_none(data.get("median_forever")),
        reviews_positive=_int_or_none(data.get("positive")),
        reviews_negative=_int_or_none(data.get("negative")),
    )
