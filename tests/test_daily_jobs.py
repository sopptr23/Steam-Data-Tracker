"""Tests for running the daily jobs when the app opens on a new day.

Steam and the database are replaced with stand-ins, so these never touch either.
"""

import pytest

from api import daily_jobs
from api.daily_jobs import DailyJobs
from collector import catalog, db, interest, jobs
from collector.http_client import HttpError


class FakeConn:
    """A stand-in connection that only works as a context manager."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def world(monkeypatch):
    """Replaces the database and every job step with stand-ins that write down what ran.

    Returns:
        A dict with "ran" (step names in order), "done" (jobs that ran today), and "ready"
        (whether the catalog counts as built).
    """
    state = {"ran": [], "done": set(), "ready": False}
    monkeypatch.setattr(db, "database_url", lambda: "postgresql://user:hunter2@example.com/db")
    monkeypatch.setattr(db, "connect", lambda url: FakeConn())
    monkeypatch.setattr(jobs, "ran_today", lambda conn, job, today: job in state["done"])
    monkeypatch.setattr(jobs, "mark_ran", lambda conn, job, today: state["done"].add(job))
    monkeypatch.setattr(catalog, "is_ready", lambda conn: state["ready"])
    monkeypatch.setattr(
        interest, "collect_wishlist_ranks", lambda *args: state["ran"].append("wishlist")
    )
    state["followers_finished"] = True
    monkeypatch.setattr(interest, "follower_targets", lambda conn, today: [1, 2])

    def collect_followers(*args, **kwargs):
        state["ran"].append("followers")
        return 2, state["followers_finished"]

    monkeypatch.setattr(interest, "collect_followers", collect_followers)
    monkeypatch.setattr(catalog, "crawl_all", lambda *args: state["ran"].append("crawl"))
    monkeypatch.setattr(catalog, "add_new_games", lambda *args: state["ran"].append("new games"))
    return state


def test_first_day_builds_the_catalog(world):
    daily = DailyJobs()
    daily.run(steam=None, http=None)
    assert world["ran"][0] == "wishlist"
    assert sorted(world["ran"][1:]) == ["crawl", "followers"]
    assert world["done"] == {"wishlist_ranks", "followers"}
    assert daily.status() == []


def test_later_days_add_new_releases_and_skip_what_already_ran(world):
    world["ready"] = True
    world["done"].add("wishlist_ranks")
    DailyJobs().run(steam=None, http=None)
    assert sorted(world["ran"]) == ["followers", "new games"]
    assert catalog.NEW_GAMES_JOB in world["done"]


def test_starts_once_per_day(world, monkeypatch):
    daily = DailyJobs()
    monkeypatch.setattr(daily, "run", lambda steam, http: None)
    assert daily.start_if_needed(None, None) is True
    daily._thread.join()
    daily._done_on = daily_jobs._today()
    assert daily.start_if_needed(None, None) is False


def test_a_steam_failure_tries_again_later_not_on_every_page_load(world, monkeypatch):
    def broken(*args):
        raise HttpError("store.steampowered.com/search/results/ failed after 4 attempts", 503)

    monkeypatch.setattr(interest, "collect_wishlist_ranks", broken)
    daily = DailyJobs()
    daily.run(steam=None, http=None)
    assert "wishlist_ranks" not in world["done"]
    assert daily._done_on is None
    assert daily.start_if_needed(None, None) is False  # Waits before trying again.


def test_waits_while_a_check_runs(monkeypatch):
    busy = iter([True, True, False])
    naps = []
    monkeypatch.setattr(daily_jobs.time, "sleep", naps.append)
    assert DailyJobs(is_busy=lambda: next(busy))._keep_going() is True
    assert naps == [daily_jobs.BUSY_WAIT_SECONDS] * 2


def test_database_errors_are_logged_without_the_password(world, monkeypatch, caplog):
    import psycopg

    def broken(conn, job, today):
        raise psycopg.OperationalError("server closed for postgresql://user:hunter2@example.com/db")

    monkeypatch.setattr(jobs, "ran_today", broken)
    DailyJobs().run(steam=None, http=None)
    assert "Daily jobs stopped" in caplog.text
    assert "hunter2" not in caplog.text


def test_job_threads_never_keep_the_app_from_stopping(world, monkeypatch):
    started = []
    real_thread = daily_jobs.threading.Thread

    def spy(*args, **kwargs):
        thread = real_thread(*args, **kwargs)
        started.append(thread)
        return thread

    monkeypatch.setattr(daily_jobs.threading, "Thread", spy)
    daily = DailyJobs()
    daily.start_if_needed(None, None)
    started[0].join()
    assert len(started) == 2  # The jobs thread and the follower thread.
    assert all(thread.daemon for thread in started)


def test_followers_left_over_get_another_try_later(world):
    world["followers_finished"] = False  # Steam Community kept refusing partway through.
    daily = DailyJobs()
    daily.run(steam=None, http=None)
    assert "followers" not in world["done"]
    assert daily._done_on is None
