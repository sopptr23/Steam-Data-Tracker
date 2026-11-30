"""Tests for running checks in the background."""

import logging

import psycopg

from api.checks import WAITING, CheckRunner
from collector import checks, comparables, db
from collector.comparables import Target
from collector.http_client import HttpError

TARGET = Target("Idea", None, {1: 1.0, 2: 0.9}, None, None)


class FakeConn:
    """A fake connection that only works as a context manager."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_database(monkeypatch):
    """Points the runner at a fake database and records what gets saved.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        A dict collecting finish_check() and fail_check() calls.
    """
    saved = {}
    monkeypatch.setattr(db, "database_url", lambda: "postgresql://user:hunter2@example.com/db")
    monkeypatch.setattr(db, "connect", lambda url: FakeConn())
    monkeypatch.setattr(
        checks, "finish_check", lambda conn, i, result: saved.__setitem__("done", (i, result))
    )
    monkeypatch.setattr(
        checks, "fail_check", lambda conn, i, reason: saved.__setitem__("failed", (i, reason))
    )
    return saved


def test_run_saves_the_result_and_reports_each_step(monkeypatch):
    saved = fake_database(monkeypatch)
    runner = CheckRunner()
    seen = []

    def compare(conn, steam, target, tag_names, *, same_price_band, on_progress, http=None):
        for step in ("Finding similar games", "Getting prices"):
            on_progress(step)
            seen.append(runner.status(3))
        return {"summary": None, "same_price_band": same_price_band}

    monkeypatch.setattr(comparables, "compare", compare)
    runner.mark_waiting(3)
    assert runner.status(3) == WAITING

    runner.run(3, TARGET, steam=None, tag_names={}, same_price_band=True)

    assert seen == ["Finding similar games", "Getting prices"]
    assert saved["done"] == (3, {"summary": None, "same_price_band": True})
    assert runner.status(3) is None


def test_steam_errors_are_saved_on_the_check(monkeypatch):
    saved = fake_database(monkeypatch)

    def broken(*args, **kwargs):
        raise HttpError("store.steampowered.com/search/results/ failed after 4 attempts", 503)

    monkeypatch.setattr(comparables, "compare", broken)
    runner = CheckRunner()
    runner.run(3, TARGET, steam=None, tag_names={})
    check_id, reason = saved["failed"]
    assert check_id == 3
    assert reason.startswith("Steam didn't answer")
    assert runner.status(3) is None


def test_database_errors_are_logged_without_the_password(monkeypatch, caplog):
    fake_database(monkeypatch)

    def broken(*args, **kwargs):
        raise psycopg.OperationalError("server closed for postgresql://user:hunter2@example.com/db")

    monkeypatch.setattr(comparables, "compare", broken)
    runner = CheckRunner()
    with caplog.at_level(logging.ERROR):
        runner.run(3, TARGET, steam=None, tag_names={})
    assert "Couldn't run check 3" in caplog.text
    assert "hunter2" not in caplog.text
    assert runner.status(3) is None
