"""Remembers what the daily background jobs have done, in the job_runs table.

Each job runs at most once a day, and a long job (like the first catalog crawl) saves where it
got to, so closing the app halfway loses nothing: the next start picks up from there.

Typical usage example:

  if not ran_today(conn, "wishlist_ranks", today):
      ...
      mark_ran(conn, "wishlist_ranks", today)
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import TypeVar

import psycopg

from collector.http_client import HttpError

logger = logging.getLogger(__name__)

T = TypeVar("T")
COOL_DOWN_SECONDS = 5 * 60  # Steam's store counts requests over about 5 minutes.
MAX_COOL_DOWNS = 3
TOO_MANY_REQUESTS = 429


@dataclass(frozen=True)
class JobState:
    """What a job has done so far.

    Attributes:
        last_run_on: The last day it finished, or None if it never has.
        cursor: Where a long job should pick up next time.
        finished: True once a one-time job (like the first catalog crawl) is done.
    """

    last_run_on: date | None = None
    cursor: int = 0
    finished: bool = False


def get_state(conn: psycopg.Connection, job: str) -> JobState:
    """Gets what a job has done so far.

    Args:
        conn: Database connection.
        job: The job's name.

    Returns:
        Its state, or a fresh one if it never ran.
    """
    row = conn.execute(
        "SELECT last_run_on, cursor, finished FROM job_runs WHERE job = %s", (job,)
    ).fetchone()
    return JobState(*row) if row else JobState()


def ran_today(conn: psycopg.Connection, job: str, today: date) -> bool:
    """Checks whether a job already finished today.

    Args:
        conn: Database connection.
        job: The job's name.
        today: Today's date.

    Returns:
        True if it did.
    """
    return get_state(conn, job).last_run_on == today


def mark_ran(conn: psycopg.Connection, job: str, today: date) -> None:
    """Notes that a job finished today.

    Args:
        conn: Database connection.
        job: The job's name.
        today: Today's date.
    """
    conn.execute(
        """
        INSERT INTO job_runs (job, last_run_on) VALUES (%s, %s)
        ON CONFLICT (job) DO UPDATE SET last_run_on = EXCLUDED.last_run_on, updated_at = now()
        """,
        (job, today),
    )


def save_progress(conn: psycopg.Connection, job: str, cursor: int, finished: bool) -> None:
    """Saves how far a long job got.

    Args:
        conn: Database connection.
        job: The job's name.
        cursor: Where to pick up next time.
        finished: True if the job is completely done.
    """
    conn.execute(
        """
        INSERT INTO job_runs (job, cursor, finished) VALUES (%s, %s, %s)
        ON CONFLICT (job) DO UPDATE
        SET cursor = EXCLUDED.cursor, finished = EXCLUDED.finished, updated_at = now()
        """,
        (job, cursor, finished),
    )


def patiently(
    call: Callable[[], T],
    sleep: Callable[[float], None] = time.sleep,
    max_cool_downs: int = MAX_COOL_DOWNS,
) -> T:
    """Runs a Steam request for a long job, waiting out "too many requests" answers.

    The HTTP client already retries a few seconds later, but Steam's store limit counts
    requests over about 5 minutes, so a long job (hundreds of pages) waits that long and tries
    the same page again. Checks don't use this, so they never stall for minutes.

    Args:
        call: Makes the request.
        sleep: Waits the given number of seconds (swapped out in tests).
        max_cool_downs: How many 5-minute waits to allow before giving up.

    Returns:
        What ``call`` returns.

    Raises:
        HttpError: If the request failed some other way, or Steam still refused after every
            wait. The job keeps its saved position and tries again later.
    """
    for cool_downs in range(max_cool_downs + 1):
        try:
            return call()
        except HttpError as exc:
            if exc.status != TOO_MANY_REQUESTS or cool_downs == max_cool_downs:
                raise
            logger.warning("Steam asked to slow down; waiting %d minutes", COOL_DOWN_SECONDS // 60)
            sleep(COOL_DOWN_SECONDS)
    raise AssertionError("unreachable")  # The loop always returns or raises.
