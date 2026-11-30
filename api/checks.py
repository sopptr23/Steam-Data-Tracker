"""Runs checks (a game or idea compared with similar past games) in the background.

A check takes a minute or two because of Steam's rate limits, so the API saves it as running,
answers straight away, and this runs it afterwards. Only one check runs at a time; one started
while another is running waits its turn. The check's page polls and shows the current step.

Typical usage example:

  runner = CheckRunner()
  runner.mark_waiting(12)
  runner.run(12, target, steam, tag_names)   # Usually as a background task.
  runner.status(12)                          # None once it's done.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping

import psycopg

from collector import checks, comparables, db
from collector.comparables import Target
from collector.http_client import HttpClient, HttpError
from collector.steam import SteamClient

logger = logging.getLogger(__name__)

WAITING = "Waiting for another check to finish"


class CheckRunner:
    """Runs one check at a time and remembers which step each check is on."""

    def __init__(self) -> None:
        """Sets up an empty runner with nothing running."""
        self._one_at_a_time = threading.Lock()
        self._status_lock = threading.Lock()
        self._status: dict[int, str] = {}

    def status(self, check_id: int) -> str | None:
        """Says what's happening for a check right now.

        Args:
            check_id: The check's ID.

        Returns:
            A short status line, like "Getting first-year reviews for 12 of 50 games", or None
            if this runner isn't working on it.
        """
        with self._status_lock:
            return self._status.get(check_id)

    def busy(self) -> bool:
        """Checks whether any check is running or waiting to run.

        Returns:
            True if one is.
        """
        with self._status_lock:
            return bool(self._status)

    def mark_waiting(self, check_id: int) -> None:
        """Notes that a check is in line to run.

        Call this before starting the background task, so the page shows progress straight away.

        Args:
            check_id: The check's ID.
        """
        self._set(check_id, WAITING)

    def _set(self, check_id: int, state: str | None) -> None:
        """Updates (or clears) a check's status.

        Args:
            check_id: The check's ID.
            state: The new status, or None to clear it.
        """
        with self._status_lock:
            if state is None:
                self._status.pop(check_id, None)
            else:
                self._status[check_id] = state

    def run(
        self,
        check_id: int,
        target: Target,
        steam: SteamClient,
        tag_names: Mapping[int, str],
        same_price_band: bool = False,
        http: HttpClient | None = None,
    ) -> None:
        """Runs a check and saves its result (or why it failed).

        Problems are logged and saved on the check, not raised, since this runs in the
        background after the page already got its answer.

        Args:
            check_id: The check's ID.
            target: The game or idea being checked.
            steam: The shared Steam client.
            tag_names: Tag ID to name.
            same_price_band: Only compare with games in the target's price band.
            http: The shared HttpClient, for reading a Steam game's followers.
        """
        with self._one_at_a_time:
            url = ""
            try:
                url = db.database_url()
                with db.connect(url) as conn:
                    self._run_and_save(
                        conn, check_id, target, steam, tag_names, same_price_band, http
                    )
            except db.MissingDatabaseUrlError as exc:
                logger.error("Couldn't run check %d: %s", check_id, exc)
            except psycopg.Error as exc:
                logger.error("Couldn't run check %d: %s", check_id, db.redact(str(exc), url))
            finally:
                self._set(check_id, None)

    def _run_and_save(
        self,
        conn: psycopg.Connection,
        check_id: int,
        target: Target,
        steam: SteamClient,
        tag_names: Mapping[int, str],
        same_price_band: bool,
        http: HttpClient | None,
    ) -> None:
        """Runs the comparison and saves the result, or saves why Steam got in the way.

        Args:
            conn: Database connection.
            check_id: The check's ID.
            target: The game or idea being checked.
            steam: The shared Steam client.
            tag_names: Tag ID to name.
            same_price_band: Only compare with games in the target's price band.
            http: The shared HttpClient, for reading a Steam game's followers.

        Raises:
            psycopg.Error: If the database failed.
        """
        try:
            result = comparables.compare(
                conn,
                steam,
                target,
                tag_names,
                same_price_band=same_price_band,
                on_progress=lambda step: self._set(check_id, step),
                http=http,
            )
        except HttpError as exc:
            logger.warning("Check %d stopped: Steam didn't answer: %s", check_id, exc)
            checks.fail_check(conn, check_id, f"Steam didn't answer: {exc}")
            return
        checks.finish_check(conn, check_id, result)
        logger.info("Finished check %d (%s)", check_id, target.name)
