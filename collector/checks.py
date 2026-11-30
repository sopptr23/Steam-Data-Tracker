"""Saves checks (a game or idea compared with similar past games) and reads them back.

A check row starts as "running", then becomes "done" with its result, or "failed" with a short
reason. Callers pass an autocommit connection, so each call saves straight away.

Typical usage example:

  check_id = create_check(conn, kind="concept", name="Co-op horror", app_id=None, inputs={...})
  finish_check(conn, check_id, comparables.compare(conn, steam, target, tag_names))
  get_check(conn, check_id)["status"]   # "done"
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

logger = logging.getLogger(__name__)

RUNNING = "running"
DONE = "done"
FAILED = "failed"
LIST_LIMIT = 100


def create_check(
    conn: psycopg.Connection,
    *,
    kind: str,
    name: str,
    app_id: int | None,
    inputs: Mapping[str, object],
) -> int:
    """Saves a new check as running.

    Args:
        conn: Database connection.
        kind: "steam_game" or "concept".
        name: What to call it in the list.
        app_id: The Steam app ID for a Steam game, or None for an idea.
        inputs: What was asked (tags, price, filters), saved as JSON.

    Returns:
        The new check's ID.
    """
    row = conn.execute(
        "INSERT INTO checks (kind, name, app_id, inputs) VALUES (%s, %s, %s, %s) "
        "RETURNING check_id",
        (kind, name, app_id, Jsonb(dict(inputs))),
    ).fetchone()
    return int(row[0])


def finish_check(conn: psycopg.Connection, check_id: int, result: Mapping[str, object]) -> None:
    """Saves a check's result and marks it done.

    Args:
        conn: Database connection.
        check_id: The check's ID.
        result: The result from comparables.compare().
    """
    conn.execute(
        "UPDATE checks SET status = %s, result = %s, error = NULL, finished_at = now() "
        "WHERE check_id = %s",
        (DONE, Jsonb(dict(result)), check_id),
    )


def fail_check(conn: psycopg.Connection, check_id: int, reason: str) -> None:
    """Marks a check as failed.

    Args:
        conn: Database connection.
        check_id: The check's ID.
        reason: A short reason to show on its page. It must not hold any credentials.
    """
    conn.execute(
        "UPDATE checks SET status = %s, error = %s, finished_at = now() WHERE check_id = %s",
        (FAILED, reason, check_id),
    )


def _iso(value: datetime | None) -> str | None:
    """Turns a timestamp into ISO text for JSON.

    Args:
        value: The timestamp, or None.

    Returns:
        The text, or None.
    """
    return value.isoformat() if value else None


def get_check(conn: psycopg.Connection, check_id: int) -> dict[str, object] | None:
    """Gets one check with its result.

    Args:
        conn: Database connection.
        check_id: The check's ID.

    Returns:
        The check as JSON-ready data, or None if there's no such check.
    """
    row = conn.execute(
        "SELECT check_id, kind, name, app_id, inputs, status, result, error, created_at, "
        "finished_at FROM checks WHERE check_id = %s",
        (check_id,),
    ).fetchone()
    if row is None:
        return None
    keys = ("check_id", "kind", "name", "app_id", "inputs", "status", "result", "error")
    check: dict[str, object] = dict(zip(keys, row[:8], strict=True))
    check["created_at"] = _iso(row[8])
    check["finished_at"] = _iso(row[9])
    return check


def list_checks(conn: psycopg.Connection, limit: int = LIST_LIMIT) -> list[dict[str, object]]:
    """Gets the newest checks, without their full results.

    Args:
        conn: Database connection.
        limit: The most checks to return.

    Returns:
        One dict per check, newest first, with the comparable games' median first-year reviews
        and the share that got 1,000 or more (None until the check is done).
    """
    rows = conn.execute(
        """
        SELECT check_id, kind, name, status, created_at,
               (result -> 'summary' ->> 'median')::numeric,
               (result -> 'summary' ->> 'count')::integer,
               (SELECT (pair ->> 1)::numeric
                  FROM jsonb_array_elements(result -> 'summary' -> 'share_over') AS pair
                 WHERE (pair ->> 0)::integer = 1000)
          FROM checks
         ORDER BY created_at DESC, check_id DESC
         LIMIT %s
        """,
        (limit,),
    ).fetchall()
    return [
        {
            "check_id": check_id,
            "kind": kind,
            "name": name,
            "status": status,
            "created_at": _iso(created_at),
            "median": float(median) if median is not None else None,
            "count": count,
            "share_over_1000": float(share) if share is not None else None,
        }
        for check_id, kind, name, status, created_at, median, count, share in rows
    ]


def delete_check(conn: psycopg.Connection, check_id: int) -> bool:
    """Deletes one check.

    Args:
        conn: Database connection.
        check_id: The check's ID.

    Returns:
        True if it was there and got deleted.
    """
    cursor = conn.execute("DELETE FROM checks WHERE check_id = %s", (check_id,))
    return cursor.rowcount > 0
