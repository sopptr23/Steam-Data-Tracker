"""Connects to the Supabase Postgres database without ever showing the connection string.

The connection string comes from the DATABASE_URL environment variable, which gets loaded from
the .env file. Error messages go through redact() first, so the URL and password never end up
in logs or on screen.

Typical usage example:

  with connect(database_url()) as conn, conn.transaction():
      conn.execute("SELECT 1")
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

import psycopg
from dotenv import load_dotenv


class MissingDatabaseUrlError(RuntimeError):
    """DATABASE_URL isn't set in the environment or the .env file."""


def database_url() -> str:
    """Gets the database connection string from the environment, loading .env first.

    Returns:
        The connection string.

    Raises:
        MissingDatabaseUrlError: If DATABASE_URL isn't set.
    """
    load_dotenv()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise MissingDatabaseUrlError("DATABASE_URL is not set. Add it to .env (see env.example).")
    return url


def connect(url: str, *, autocommit: bool = True) -> psycopg.Connection:
    """Connects to the database.

    With autocommit on, each statement saves right away unless it's inside a
    ``with conn.transaction():`` block, which saves everything at once or nothing at all.

    Args:
        url: The Postgres connection string.
        autocommit: Whether statements outside a transaction block save right away.

    Returns:
        The open connection.

    Raises:
        psycopg.Error: If it couldn't connect.
    """
    # Turning off prepared statements lets this work through Supabase's transaction pooler.
    return psycopg.connect(url, autocommit=autocommit, prepare_threshold=None)


def redact(text: str, url: str) -> str:
    """Takes the database URL and its password out of a message so it's safe to show.

    Args:
        text: The message, usually a database error.
        url: The connection string to hide.

    Returns:
        The message with the secrets swapped for ``***``.
    """
    secrets = [url]
    try:
        password = urlsplit(url).password
    except ValueError:
        password = None
    if password:
        secrets.append(password)
    for secret in secrets:
        text = text.replace(secret, "***")
    return text
