"""Makes GET requests to Steam without getting rate limited.

All the Steam data sources share one HttpClient. It waits between requests to the same site,
tries again when a request fails for a temporary reason, and logs what happened. Logs only show
the site and path of a URL, never the query string, so things like API keys can't end up in the
logs.

Typical usage example:

  http = HttpClient()
  data = http.get_json("https://api.steampowered.com/...", {"appid": 646570})
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

import requests

logger = logging.getLogger(__name__)

# How many seconds to wait between two requests to the same site.
DEFAULT_MIN_INTERVALS: dict[str, float] = {
    "store.steampowered.com": 1.5,  # The store allows about 200 requests every 5 minutes.
    # Steam Community answers 429 (too many requests) for minutes at a time if pushed;
    # 1.5 seconds was too fast for the daily follower reads.
    "steamcommunity.com": 3.0,
    "api.steampowered.com": 0.5,
    "steamspy.com": 1.0,  # SteamSpy asks for 1 request per second at most.
    "steamcharts.com": 1.0,  # Not run by Steam, so we go easy on it too.
}
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER_SECONDS = 300.0
USER_AGENT = "steam-data-tracker/0.1"

Params = Mapping[str, str | int]


class HttpError(Exception):
    """A request that failed for good.

    Either the server sent an error that retrying won't fix, or we ran out of retries.

    Attributes:
        status: The last HTTP status code we got back, or None if the server never answered
            (for example, the connection kept failing).
    """

    def __init__(self, message: str, status: int | None = None) -> None:
        """Sets up the error.

        Args:
            message: What went wrong. Shouldn't include query strings or secrets.
            status: The last HTTP status code we got back, if there was one.
        """
        super().__init__(message)
        self.status = status


def describe(url: str) -> str:
    """Gets just the site and path from a URL, without the query string.

    Use this any time a URL goes into a log or error message, so things like API keys in the
    query string never get written out.

    Args:
        url: Any URL.

    Returns:
        The URL as ``site/path``.
    """
    parts = urlsplit(url)
    return f"{parts.hostname}{parts.path}"


def _retry_after(response: requests.Response) -> float | None:
    """Gets how long the server told us to wait before trying again.

    Args:
        response: A 429 or 5xx response.

    Returns:
        The wait in seconds from the Retry-After header (never more than
        MAX_RETRY_AFTER_SECONDS), or None if the header is missing or isn't a number.
    """
    value = response.headers.get("Retry-After", "")
    try:
        return min(float(value), MAX_RETRY_AFTER_SECONDS)
    except ValueError:
        return None


class HttpClient:
    """Sends GET requests with rate limits and retries. Shared by all the Steam data sources.

    Requests to the same site are spaced out by that site's wait time. If a request fails
    because of a connection problem, a timeout, a 429 or a 5xx error, it gets retried, waiting
    longer each time (or as long as the server asks). Any other 4xx error fails right away.
    """

    def __init__(
        self,
        session: requests.Session | None = None,
        *,
        min_intervals: Mapping[str, float] | None = None,
        default_interval: float = 1.0,
        max_attempts: int = 4,
        backoff_seconds: float = 2.0,
        timeout_seconds: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Sets up the client.

        Args:
            session: The requests session to use. Makes a new one if not given.
            min_intervals: Seconds to wait between requests for each site. Uses
                DEFAULT_MIN_INTERVALS if not given.
            default_interval: Seconds to wait for sites that aren't in ``min_intervals``.
            max_attempts: How many times to try a request in total, counting the first try.
            backoff_seconds: How long to wait before the first retry. Doubles each retry.
            timeout_seconds: How long to wait for a response before giving up on that try.
            sleep: Function used to wait. Tests pass a fake one so they don't actually wait.
            clock: Clock used to time the waits. Tests pass a fake one.
        """
        self._session = session or requests.Session()
        self._session.headers.setdefault("User-Agent", USER_AGENT)
        self._min_intervals = dict(
            DEFAULT_MIN_INTERVALS if min_intervals is None else min_intervals
        )
        self._default_interval = default_interval
        self._max_attempts = max_attempts
        self._backoff_seconds = backoff_seconds
        self._timeout_seconds = timeout_seconds
        self._sleep = sleep
        self._clock = clock
        self._last_request: dict[str, float] = {}
        self._lock = threading.Lock()

    def get_json(self, url: str, params: Params | None = None) -> Any:  # noqa: ANN401 - JSON
        """Sends a GET request and reads the response as JSON.

        Args:
            url: The URL, without a query string.
            params: Query parameters to add to the URL.

        Returns:
            The JSON response.

        Raises:
            HttpError: If the request failed or the response wasn't JSON.
        """
        response = self._get(url, params)
        try:
            return response.json()
        except ValueError as exc:
            raise HttpError(f"{describe(url)} did not return JSON", response.status_code) from exc

    def get_text(self, url: str, params: Params | None = None) -> str:
        """Sends a GET request and returns the response as text.

        Args:
            url: The URL, without a query string.
            params: Query parameters to add to the URL.

        Returns:
            The response body.

        Raises:
            HttpError: If the request failed.
        """
        return self._get(url, params).text

    def _wait_turn(self, host: str) -> None:
        """Waits until enough time has passed since the last request to this site.

        The app can send requests from more than one thread at once (a page search while a new
        group's numbers are being collected), so each request books its time slot under a lock
        and then waits for it outside the lock.

        Args:
            host: The site we're about to send a request to.
        """
        interval = self._min_intervals.get(host, self._default_interval)
        with self._lock:
            now = self._clock()
            last = self._last_request.get(host)
            slot = now if last is None else max(now, last + interval)
            self._last_request[host] = slot
        if slot > now:
            self._sleep(slot - now)

    def _attempt(self, url: str, params: Params | None) -> tuple[requests.Response | None, str]:
        """Sends one request, after waiting our turn for that site.

        Args:
            url: The URL, without a query string.
            params: Query parameters to add to the URL.

        Returns:
            A (response, problem) pair. If it worked, problem is an empty string. If it failed
            in a way worth retrying, problem says what happened, and response is the failed
            response (or None if the server never answered).

        Raises:
            HttpError: If the server sent back an error that retrying won't fix.
        """
        self._wait_turn(urlsplit(url).hostname or "")
        logger.debug("GET %s", describe(url))
        try:
            response = self._session.get(url, params=params, timeout=self._timeout_seconds)
        except (requests.ConnectionError, requests.Timeout) as exc:
            return None, type(exc).__name__
        if response.status_code < 400:
            return response, ""
        if response.status_code not in RETRY_STATUSES:
            raise HttpError(
                f"{describe(url)} returned HTTP {response.status_code}", response.status_code
            )
        return response, f"HTTP {response.status_code}"

    def _get(self, url: str, params: Params | None) -> requests.Response:
        """Sends a GET request, retrying on connection problems, timeouts, 429s and 5xx errors.

        Args:
            url: The URL, without a query string.
            params: Query parameters to add to the URL.

        Returns:
            The first response that worked.

        Raises:
            HttpError: If the server sent an error that retrying won't fix, or every try failed.
        """
        problem, status = "", None
        for attempt in range(1, self._max_attempts + 1):
            response, problem = self._attempt(url, params)
            if response is not None and not problem:
                return response
            status = response.status_code if response is not None else None
            if attempt == self._max_attempts:
                break
            delay = _retry_after(response) if response is not None else None
            if delay is None:
                delay = self._backoff_seconds * 2 ** (attempt - 1)
            logger.warning(
                "%s failed (%s); retry %d of %d in %.1fs",
                describe(url),
                problem,
                attempt,
                self._max_attempts - 1,
                delay,
            )
            self._sleep(delay)
        raise HttpError(
            f"{describe(url)} failed after {self._max_attempts} attempts ({problem})", status
        )
