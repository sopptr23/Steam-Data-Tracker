"""Tests for HttpClient: waiting between requests, retries, and keeping secrets out of logs."""

import logging

import pytest
import requests

from collector.http_client import HttpClient, HttpError, describe


class FakeResponse:
    """A fake requests.Response for tests.

    Attributes:
        status_code: The HTTP status code.
        headers: The response headers.
        text: The response body as text.
    """

    def __init__(self, status=200, body=None, headers=None, text=None):
        """Sets up the fake response.

        Args:
            status: The HTTP status code.
            body: What json() should return. If None, json() fails like the body isn't JSON.
            headers: The response headers, like {"Retry-After": "7"}.
            text: The response body as text.
        """
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.text = text if text is not None else ""

    def json(self):
        """Reads the body as JSON.

        Returns:
            The JSON body that was passed in when the fake was made.

        Raises:
            ValueError: If the fake doesn't have a JSON body.
        """
        if self._body is None:
            raise ValueError("not json")
        return self._body


class FakeSession:
    """A fake requests.Session that returns (or raises) whatever it was given, in order.

    Attributes:
        outcomes: The responses (or exceptions) it still has to hand out.
        headers: The session headers. HttpClient puts its User-Agent here.
        calls: Every request made so far, as (url, params) pairs.
    """

    def __init__(self, *outcomes):
        """Sets up the fake session.

        Args:
            *outcomes: For each request, a FakeResponse to return or an exception to raise.
        """
        self.outcomes = list(outcomes)
        self.headers = {}
        self.calls = []

    def get(self, url, params=None, timeout=None):
        """Saves the request and hands out the next outcome.

        Args:
            url: The URL that was requested.
            params: The query parameters.
            timeout: Ignored.

        Returns:
            The next FakeResponse in line.

        Raises:
            Exception: If the next outcome in line is an exception.
        """
        self.calls.append((url, params))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class Clock:
    """A fake clock. Sleeping just moves the time forward right away and gets written down.

    Attributes:
        now: The current fake time, in seconds.
        sleeps: Every sleep asked for so far, in seconds, rounded to 3 decimal places.
    """

    def __init__(self):
        """Starts the clock at 0 with no sleeps."""
        self.now = 0.0
        self.sleeps = []

    def time(self):
        """Gets the fake time.

        Returns:
            The current fake time, in seconds.
        """
        return self.now

    def sleep(self, seconds):
        """Writes down the sleep and moves the clock forward without actually waiting.

        Args:
            seconds: How long the code asked to sleep.
        """
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


def make_client(session, clock, **kwargs):
    """Makes an HttpClient that uses the fakes, with no waiting unless the test sets some.

    Args:
        session: The FakeSession to send requests through.
        clock: The fake Clock to use for sleeping and timing.
        **kwargs: Any other HttpClient options, like min_intervals or max_attempts.

    Returns:
        The client.
    """
    kwargs.setdefault("min_intervals", {})
    kwargs.setdefault("default_interval", 0.0)
    return HttpClient(session, sleep=clock.sleep, clock=clock.time, **kwargs)


def test_get_json_returns_body_and_sets_user_agent():
    session, clock = FakeSession(FakeResponse(body={"ok": 1})), Clock()
    client = make_client(session, clock)
    assert client.get_json("https://a.test/x", {"q": 1}) == {"ok": 1}
    assert session.calls == [("https://a.test/x", {"q": 1})]
    assert "steam-data-tracker" in session.headers["User-Agent"]


def test_get_text_returns_body():
    session = FakeSession(FakeResponse(text="<html>"))
    assert make_client(session, Clock()).get_text("https://a.test/") == "<html>"


def test_rate_limit_waits_between_requests_to_same_host():
    session, clock = FakeSession(FakeResponse(body={}), FakeResponse(body={})), Clock()
    client = make_client(session, clock, min_intervals={"a.test": 2.0})
    client.get_json("https://a.test/1")
    client.get_json("https://a.test/2")
    assert clock.sleeps == [2.0]


def test_rate_limit_counts_time_already_passed():
    session, clock = FakeSession(FakeResponse(body={}), FakeResponse(body={})), Clock()
    client = make_client(session, clock, min_intervals={"a.test": 2.0})
    client.get_json("https://a.test/1")
    clock.now += 1.5
    client.get_json("https://a.test/2")
    assert clock.sleeps == [0.5]


def test_rate_limit_is_per_host():
    session, clock = FakeSession(FakeResponse(body={}), FakeResponse(body={})), Clock()
    client = make_client(session, clock, min_intervals={"a.test": 2.0, "b.test": 2.0})
    client.get_json("https://a.test/1")
    client.get_json("https://b.test/1")
    assert clock.sleeps == []


def test_retries_server_error_with_backoff_then_succeeds():
    session = FakeSession(FakeResponse(503), FakeResponse(502), FakeResponse(body={"ok": 1}))
    clock = Clock()
    assert make_client(session, clock).get_json("https://a.test/") == {"ok": 1}
    assert clock.sleeps == [2.0, 4.0]


def test_honors_retry_after_on_429():
    session = FakeSession(FakeResponse(429, headers={"Retry-After": "7"}), FakeResponse(body={}))
    clock = Clock()
    make_client(session, clock).get_json("https://a.test/")
    assert clock.sleeps == [7.0]


def test_retry_after_is_capped():
    session = FakeSession(
        FakeResponse(429, headers={"Retry-After": "99999"}), FakeResponse(body={})
    )
    clock = Clock()
    make_client(session, clock).get_json("https://a.test/")
    assert clock.sleeps == [300.0]


def test_gives_up_after_max_attempts():
    session, clock = FakeSession(*[FakeResponse(503) for _ in range(4)]), Clock()
    with pytest.raises(HttpError, match="failed after 4 attempts") as exc_info:
        make_client(session, clock).get_json("https://a.test/")
    assert exc_info.value.status == 503
    assert len(session.calls) == 4
    assert clock.sleeps == [2.0, 4.0, 8.0]


def test_client_error_is_not_retried():
    session, clock = FakeSession(FakeResponse(404)), Clock()
    with pytest.raises(HttpError, match="HTTP 404") as exc_info:
        make_client(session, clock).get_json("https://a.test/")
    assert exc_info.value.status == 404
    assert len(session.calls) == 1
    assert clock.sleeps == []


def test_connection_errors_and_timeouts_are_retried():
    session = FakeSession(
        requests.ConnectionError("boom"), requests.Timeout("slow"), FakeResponse(body={"ok": 1})
    )
    assert make_client(session, Clock()).get_json("https://a.test/") == {"ok": 1}


def test_connection_error_on_every_attempt_raises_without_status():
    session = FakeSession(*[requests.ConnectionError("down") for _ in range(2)])
    with pytest.raises(HttpError, match="ConnectionError") as exc_info:
        make_client(session, Clock(), max_attempts=2).get_json("https://a.test/")
    assert exc_info.value.status is None


def test_non_json_body_raises():
    session = FakeSession(FakeResponse(body=None, text="<html>"))
    with pytest.raises(HttpError, match="did not return JSON"):
        make_client(session, Clock()).get_json("https://a.test/")


def test_logs_never_include_query_parameters(caplog):
    caplog.set_level(logging.DEBUG, logger="collector.http_client")
    session = FakeSession(FakeResponse(503), FakeResponse(body={}))
    make_client(session, Clock()).get_json("https://a.test/path", {"key": "s3cret-key"})
    assert "a.test/path" in caplog.text
    assert "s3cret-key" not in caplog.text


def test_describe_drops_query_string():
    assert describe("https://a.test/p/q?key=s3cret&x=1") == "a.test/p/q"


def test_requests_at_the_same_moment_get_their_own_time_slots():
    # Sleeping doesn't move the clock here, like two threads asking at the same moment.
    sleeps = []
    client = HttpClient(
        FakeSession(), min_intervals={"a.test": 2.0}, sleep=sleeps.append, clock=lambda: 0.0
    )
    for _ in range(3):
        client._wait_turn("a.test")
    assert sleeps == [2.0, 4.0]
