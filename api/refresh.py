"""Collects a group's numbers in the background right after the group is created or updated.

This way a new group's page fills in by itself within a few minutes, instead of waiting for the
next daily run. Only one group gets collected at a time, so Steam's rate limits hold; a group
saved while another is collecting waits its turn.

Typical usage example:

  refresher = Refresher()
  refresher.mark_waiting("roguelike_deckbuilders")
  refresher.refresh("roguelike_deckbuilders", steam, http)   # Usually as a background task.
  refresher.status("roguelike_deckbuilders")                 # None once it's done.
"""

from __future__ import annotations

import logging
import threading

import psycopg

from collector import daily, db, store
from collector.http_client import HttpClient
from collector.steam import SteamClient

logger = logging.getLogger(__name__)

WAITING = "waiting"


class Refresher:
    """Runs the collector for one group at a time and remembers which step each group is on."""

    def __init__(self) -> None:
        """Sets up an empty refresher with nothing running."""
        self._one_at_a_time = threading.Lock()
        self._status_lock = threading.Lock()
        self._status: dict[str, str] = {}

    def status(self, slug: str) -> str | None:
        """Says what's happening for a group right now.

        Args:
            slug: The group's key.

        Returns:
            "waiting" if it's in line, a step name like "players" or "reviews" while it's being
            collected, or None if nothing is happening for it.
        """
        with self._status_lock:
            return self._status.get(slug)

    def busy(self) -> bool:
        """Checks whether any group is running or waiting to run.

        Returns:
            True if one is.
        """
        with self._status_lock:
            return bool(self._status)

    def mark_waiting(self, slug: str) -> None:
        """Notes that a group is in line to be collected.

        Call this before starting the background task, so the page shows the banner straight
        away.

        Args:
            slug: The group's key.
        """
        self._set(slug, WAITING)

    def _set(self, slug: str, state: str | None) -> None:
        """Updates (or clears) a group's status.

        Args:
            slug: The group's key.
            state: The new status, or None to clear it.
        """
        with self._status_lock:
            if state is None:
                self._status.pop(slug, None)
            else:
                self._status[slug] = state

    def refresh(self, slug: str, steam: SteamClient, http: HttpClient) -> None:
        """Collects today's numbers and reviews for every game in a group.

        Problems are logged, not raised, since this runs in the background after the page has
        already gotten its answer.

        Args:
            slug: The group's key.
            steam: The shared Steam client.
            http: The shared HTTP client.
        """
        with self._one_at_a_time:
            url = ""
            try:
                url = db.database_url()
                with db.connect(url) as conn:
                    app_ids = store.group_games(conn, slug)
                    report = daily.run(
                        conn,
                        steam,
                        http,
                        app_ids=app_ids,
                        review_games=len(app_ids),
                        on_step=lambda step: self._set(slug, step),
                    )
                logger.info("Collected group %s: %s", slug, report.summary())
            except db.MissingDatabaseUrlError as exc:
                logger.error("Couldn't collect group %s: %s", slug, exc)
            except psycopg.Error as exc:
                logger.error("Couldn't collect group %s: %s", slug, db.redact(str(exc), url))
            finally:
                self._set(slug, None)
