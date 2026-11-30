"""Runs the daily background jobs when the app opens on a new day.

There's no scheduled task: opening the app (the API starting, or the groups or checks list
loading) starts the jobs if today's haven't finished. They are:

1. Today's most-wishlisted list (about 3 minutes), which also adds new upcoming games to the
   catalog.
2. Two jobs side by side, since they use different Steam sites with separate rate limits:
   - Store: new releases into the catalog, or the first full catalog crawl if that isn't done
     (about an hour the first time, in pieces if the app closes).
   - Community: follower counts (daily for top wishlisted, tracked and checked games, weekly for
     other upcoming games).

Every job saves as it goes and skips what's already done today, so closing the app loses
nothing. While a check or a group collection runs, the jobs pause so those stay quick.

Typical usage example:

  daily = DailyJobs(is_busy=lambda: check_runner.busy())
  daily.start_if_needed(steam, http)   # Returns straight away; work happens in threads.
  daily.status()                       # ["Reading followers: 120 of 1,400 games", ...]
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime

import psycopg

from collector import catalog, db, interest, jobs
from collector.http_client import HttpClient, HttpError
from collector.steam import SteamClient

logger = logging.getLogger(__name__)

WISHLIST_JOB = "wishlist_ranks"
FOLLOWERS_JOB = "followers"
BUSY_WAIT_SECONDS = 2.0
RETRY_AFTER_SECONDS = 10 * 60  # After a failed run, wait this long before trying again.


def _today() -> date:
    """Gets today's date in UTC, the date snapshots are filed under.

    Returns:
        Today's date.
    """
    return datetime.now(UTC).date()


class DailyJobs:
    """Starts the daily jobs once per day and reports what they're doing."""

    def __init__(self, is_busy: Callable[[], bool] = lambda: False) -> None:
        """Sets up the jobs with nothing running.

        Args:
            is_busy: Returns True while something more important (a check, a group being
                collected) is using Steam. The jobs wait while it does.
        """
        self._is_busy = is_busy
        self._lock = threading.Lock()
        self._status: dict[str, str] = {}
        self._thread: threading.Thread | None = None
        self._done_on: date | None = None
        self._retry_at = 0.0
        self._failed = False

    def status(self) -> list[str]:
        """Says what the jobs are doing right now.

        Returns:
            One short status line per running job, or an empty list when idle.
        """
        with self._lock:
            return list(self._status.values())

    def running(self) -> bool:
        """Checks whether the jobs are running.

        Returns:
            True if they are.
        """
        return self._thread is not None and self._thread.is_alive()

    def start_if_needed(self, steam: SteamClient, http: HttpClient) -> bool:
        """Starts today's jobs in the background unless they're running or already done today.

        Args:
            steam: The shared Steam client.
            http: The shared HTTP client.

        Returns:
            True if it started them.
        """
        with self._lock:
            if self._done_on == _today() or (self._thread and self._thread.is_alive()):
                return False
            if time.monotonic() < self._retry_at:
                return False
            self._thread = threading.Thread(
                target=self.run, args=(steam, http), name="daily-jobs", daemon=True
            )
            self._thread.start()
        return True

    def _set(self, job: str, line: str | None) -> None:
        """Updates (or clears) one job's status line.

        Args:
            job: Which job.
            line: The status line, or None to clear it.
        """
        with self._lock:
            if line is None:
                self._status.pop(job, None)
            else:
                self._status[job] = line

    def _keep_going(self) -> bool:
        """Waits while a check or group collection is running, then says to carry on.

        Returns:
            Always True. It's the waiting that matters.
        """
        while self._is_busy():
            time.sleep(BUSY_WAIT_SECONDS)
        return True

    def run(self, steam: SteamClient, http: HttpClient) -> None:
        """Runs today's jobs. Problems are logged, never raised, since this runs in the background.

        Args:
            steam: The shared Steam client.
            http: The shared HTTP client.
        """
        today = _today()
        url = ""
        self._failed = False
        try:
            url = db.database_url()
            self._wishlist(url, steam, today)
            # Daemon, like the main jobs thread, so stopping or reloading the app never waits
            # hours for the follower reads to finish. Progress is saved per game anyway.
            community = threading.Thread(
                target=self._followers, args=(url, http, today), name="followers", daemon=True
            )
            community.start()
            self._catalog(url, steam, today)
            community.join()
        except db.MissingDatabaseUrlError as exc:
            logger.error("Daily jobs couldn't start: %s", exc)
            self._failed = True
        except psycopg.Error as exc:
            logger.error("Daily jobs stopped: %s", db.redact(str(exc), url))
            self._failed = True
        finally:
            self._finish(today)

    def _finish(self, today: date) -> None:
        """Notes that today's run ended: done for the day, or to be tried again in a while.

        Args:
            today: The day the run was for.
        """
        with self._lock:
            self._status.clear()
            if self._failed:
                self._retry_at = time.monotonic() + RETRY_AFTER_SECONDS
                logger.info("Daily jobs will try again in %d minutes", RETRY_AFTER_SECONDS // 60)
            else:
                self._done_on = today
                logger.info("Daily jobs finished for %s", today)

    def _wishlist(self, url: str, steam: SteamClient, today: date) -> None:
        """Saves today's most-wishlisted list, once a day.

        Args:
            url: Database URL.
            steam: The Steam client.
            today: Today's date.

        Raises:
            psycopg.Error: If the database failed.
        """
        with db.connect(url) as conn:
            if jobs.ran_today(conn, WISHLIST_JOB, today):
                return
            self._keep_going()
            try:
                interest.collect_wishlist_ranks(
                    steam, conn, today, lambda line: self._set(WISHLIST_JOB, line)
                )
                jobs.mark_ran(conn, WISHLIST_JOB, today)
            except HttpError as exc:
                logger.warning("Wishlist list stopped, will try again later: %s", exc)
                self._failed = True
            finally:
                self._set(WISHLIST_JOB, None)

    def _followers(self, url: str, http: HttpClient, today: date) -> None:
        """Reads today's follower counts. Runs in its own thread with its own connection.

        Args:
            url: Database URL.
            http: The HTTP client.
            today: Today's date.
        """
        try:
            with db.connect(url) as conn:
                if jobs.ran_today(conn, FOLLOWERS_JOB, today):
                    return
                targets = interest.follower_targets(conn, today)
                _, finished = interest.collect_followers(
                    http,
                    conn,
                    targets,
                    today,
                    keep_going=self._keep_going,
                    on_progress=lambda line: self._set(FOLLOWERS_JOB, line),
                )
                # Only done for the day once the whole list was read; otherwise the next try (in
                # RETRY_AFTER_SECONDS) picks up the games that don't have today's count yet.
                if finished:
                    jobs.mark_ran(conn, FOLLOWERS_JOB, today)
                else:
                    logger.info("Followers stopped early; the rest get read later today")
                    self._failed = True
        except psycopg.Error as exc:
            logger.error("Follower job stopped: %s", db.redact(str(exc), url))
            self._failed = True
        finally:
            self._set(FOLLOWERS_JOB, None)

    def _catalog(self, url: str, steam: SteamClient, today: date) -> None:
        """Builds the catalog the first time, then adds new releases once a day.

        Args:
            url: Database URL.
            steam: The Steam client.
            today: Today's date.

        Raises:
            psycopg.Error: If the database failed.
        """
        progress = lambda line: self._set(catalog.FULL_CRAWL_JOB, line)  # noqa: E731
        with db.connect(url) as conn:
            try:
                if not catalog.is_ready(conn):
                    catalog.crawl_all(steam, conn, today, self._keep_going, progress)
                elif not jobs.ran_today(conn, catalog.NEW_GAMES_JOB, today):
                    self._keep_going()
                    catalog.add_new_games(steam, conn, today, progress)
                    jobs.mark_ran(conn, catalog.NEW_GAMES_JOB, today)
            except HttpError as exc:
                logger.warning("Catalog job stopped, will pick up later: %s", exc)
                self._failed = True
            finally:
                self._set(catalog.FULL_CRAWL_JOB, None)
