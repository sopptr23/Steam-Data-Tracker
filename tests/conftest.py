"""Shared test helpers: saved Steam responses and a fake HTTP client.

The tests never talk to Steam. If a test tries to make a real HTTP request, it fails, so
everything runs on the saved responses in tests/fixtures/steam/.

Typical usage example:

  def test_something(fake_http, fixture_json):
      http = fake_http(fixture_json("players_646570.json"))
      assert SteamClient(http).get_current_players(646570) == 6757
"""

import json
from pathlib import Path

import pytest
import requests

from collector import db

FIXTURES = Path(__file__).parent / "fixtures" / "steam"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Makes any test that tries a real HTTP request fail.

    Args:
        monkeypatch: Pytest's monkeypatch fixture, used to swap out how requests sends things.
    """

    def blocked(*args, **kwargs):
        """Fails no matter what it's called with.

        Args:
            *args: Ignored.
            **kwargs: Ignored.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("Tests must not make live HTTP calls; use tests/fixtures/steam/")

    monkeypatch.setattr(requests.Session, "request", blocked)


@pytest.fixture(autouse=True)
def _no_real_database(monkeypatch):
    """Makes any test that tries to use the real database (from .env) fail.

    Tests that need a database URL set their own fake one. Database tests in tests/sql/ use
    TEST_DATABASE_URL directly, so they aren't affected.

    Args:
        monkeypatch: Pytest's monkeypatch fixture, used to swap out db.database_url().
    """

    def blocked():
        """Fails no matter what.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("Tests must not use the real database from .env")

    monkeypatch.setattr(db, "database_url", blocked)


def load_json(name):
    """Loads a saved JSON response.

    Args:
        name: The file name inside tests/fixtures/steam/.

    Returns:
        The JSON data.
    """
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def load_text(name):
    """Loads a saved text response, like an HTML page.

    Args:
        name: The file name inside tests/fixtures/steam/.

    Returns:
        The file's text.
    """
    return (FIXTURES / name).read_text(encoding="utf-8")


class FakeHttp:
    """A fake HttpClient for tests.

    It hands back saved responses in order and remembers every request.

    Attributes:
        responses: The responses it still has to hand out. If one of them is an exception, it
            gets raised instead of returned.
        calls: Every request made so far, as (url, params) pairs.
    """

    def __init__(self, *responses):
        """Sets up the fake.

        Args:
            *responses: What each request should return (or raise), in order.
        """
        self.responses = list(responses)
        self.calls = []

    def get_json(self, url, params=None):
        """Saves the request and returns the next saved response.

        Args:
            url: The URL that was requested.
            params: The query parameters.

        Returns:
            The next saved response.

        Raises:
            Exception: If the next saved response is an exception.
        """
        return self._next(url, params)

    def get_text(self, url, params=None):
        """Saves the request and returns the next saved response.

        Args:
            url: The URL that was requested.
            params: The query parameters.

        Returns:
            The next saved response.

        Raises:
            Exception: If the next saved response is an exception.
        """
        return self._next(url, params)

    def _next(self, url, params):
        """Saves a request and hands out the next saved response.

        Args:
            url: The URL that was requested.
            params: The query parameters. A copy gets saved, so changing them later doesn't
                change what we saved.

        Returns:
            The next saved response.

        Raises:
            Exception: If the next saved response is an exception.
        """
        self.calls.append((url, dict(params or {})))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def fixture_json():
    """Gives tests the function for loading saved JSON.

    Returns:
        The load_json function.
    """
    return load_json


@pytest.fixture
def fixture_text():
    """Gives tests the function for loading saved text.

    Returns:
        The load_text function.
    """
    return load_text


@pytest.fixture
def fake_http():
    """Gives tests the FakeHttp class, so each test can make one with its own responses.

    Returns:
        The FakeHttp class.
    """
    return FakeHttp
