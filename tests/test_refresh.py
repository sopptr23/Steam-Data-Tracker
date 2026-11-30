"""Tests for collecting a group's numbers in the background after it's saved."""

import logging

import psycopg

from api.refresh import Refresher
from collector import daily, db, store


class FakeConn:
    """A fake connection that only works as a context manager."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_database(monkeypatch, games):
    """Points the refresher at a fake database holding one group's games.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
        games: The app IDs store.group_games() should return.
    """
    monkeypatch.setattr(db, "database_url", lambda: "postgresql://user:hunter2@example.com/db")
    monkeypatch.setattr(db, "connect", lambda url: FakeConn())
    monkeypatch.setattr(store, "group_games", lambda conn, slug: list(games))


def test_refresh_collects_only_the_groups_games_and_reports_each_step(monkeypatch):
    fake_database(monkeypatch, [10, 20])
    refresher = Refresher()
    seen = {}

    def run(conn, steam, http, *, app_ids, review_games, on_step):
        seen["args"] = (app_ids, review_games)
        for step in ("ratings", "players", "reviews"):
            on_step(step)
            seen.setdefault("statuses", []).append(refresher.status("decks"))
        return daily.Report(games=len(app_ids))

    monkeypatch.setattr(daily, "run", run)
    refresher.mark_waiting("decks")
    assert refresher.status("decks") == "waiting"

    refresher.refresh("decks", steam=None, http=None)

    assert seen["args"] == ([10, 20], 2)  # Reviews for every game in the group.
    assert seen["statuses"] == ["ratings", "players", "reviews"]
    assert refresher.status("decks") is None


def test_refresh_logs_database_errors_without_the_password(monkeypatch, caplog):
    fake_database(monkeypatch, [10])

    def broken(*args, **kwargs):
        raise psycopg.OperationalError("server closed for postgresql://user:hunter2@example.com/db")

    monkeypatch.setattr(daily, "run", broken)
    refresher = Refresher()
    refresher.mark_waiting("decks")
    with caplog.at_level(logging.ERROR):
        refresher.refresh("decks", steam=None, http=None)
    assert "Couldn't collect group decks" in caplog.text
    assert "hunter2" not in caplog.text
    assert refresher.status("decks") is None


def test_refresh_without_database_url_just_logs(monkeypatch, caplog):
    def missing():
        raise db.MissingDatabaseUrlError("DATABASE_URL is not set.")

    monkeypatch.setattr(db, "database_url", missing)
    refresher = Refresher()
    with caplog.at_level(logging.ERROR):
        refresher.refresh("decks", steam=None, http=None)
    assert "DATABASE_URL is not set" in caplog.text


def test_status_is_none_for_groups_with_nothing_going_on():
    assert Refresher().status("anything") is None
