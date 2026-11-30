"""Saves what the collector gets from Steam into the database.

Every write is an upsert, so running the collector twice on the same day updates that day's
rows instead of adding new ones.

Typical usage example:

  with db.connect(db.database_url()) as conn:
      for app_id in tracked_games(conn):
          save_snapshot(conn, app_id, utc_today(), {"players_current": 1234})
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime

import psycopg
from psycopg import sql

from collector.community import Review
from collector.steam import AppDetails

# The game_snapshots columns the collector is allowed to fill in.
SNAPSHOT_COLUMNS = frozenset(
    {
        "players_current",
        "players_peak",
        "reviews_positive",
        "reviews_negative",
        "review_count",
        "review_pct_positive",
        "review_score_label",
        "price_initial_cents",
        "price_final_cents",
        "discount_pct",
        "currency",
        "owners_low",
        "owners_high",
        "playtime_avg_minutes",
        "playtime_median_minutes",
    }
)
UNAVAILABLE = "unavailable"  # app_type for games whose store page is gone.


def utc_today() -> date:
    """Gets today's date in UTC, which is the day snapshots are filed under.

    Returns:
        Today's UTC date.
    """
    return datetime.now(UTC).date()


def tracked_games(conn: psycopg.Connection) -> list[int]:
    """Gets every game that's in at least one group.

    Args:
        conn: An open database connection.

    Returns:
        App IDs, smallest first.
    """
    rows = conn.execute("SELECT DISTINCT app_id FROM game_segments ORDER BY app_id").fetchall()
    return [r[0] for r in rows]


def group_games(conn: psycopg.Connection, slug: str) -> list[int]:
    """Gets the games in one group.

    Args:
        conn: An open database connection.
        slug: The group's key.

    Returns:
        App IDs, smallest first. Empty if there's no such group.
    """
    rows = conn.execute(
        "SELECT gs.app_id FROM game_segments gs JOIN segments s USING (segment_id)"
        " WHERE s.slug = %s ORDER BY gs.app_id",
        (slug,),
    ).fetchall()
    return [r[0] for r in rows]


def games_due_for_details(
    conn: psycopg.Connection, app_ids: list[int], max_age_days: int
) -> list[int]:
    """Picks the games whose store details are missing or older than ``max_age_days``.

    Args:
        conn: An open database connection.
        app_ids: The games to consider.
        max_age_days: How old details can get before we refresh them.

    Returns:
        App IDs, the most out of date first.
    """
    rows = conn.execute(
        "SELECT app_id FROM games WHERE app_id = ANY(%s)"
        " AND (app_type IS NULL OR updated_at < now() - make_interval(days => %s))"
        " ORDER BY app_type IS NOT NULL, updated_at, app_id",
        (app_ids, max_age_days),
    ).fetchall()
    return [r[0] for r in rows]


def games_due_for_reviews(
    conn: psycopg.Connection, app_ids: list[int], max_age_days: int, limit: int
) -> list[int]:
    """Picks which games get their reviews refreshed this run.

    Games with no saved reviews go first, then the ones refreshed longest ago. Only games not
    refreshed in ``max_age_days`` count, so every game comes up about once a week.

    Args:
        conn: An open database connection.
        app_ids: The games to consider.
        max_age_days: How old the newest saved reviews can get before we refresh them.
        limit: The most games to pick.

    Returns:
        App IDs, in the order to refresh them.
    """
    rows = conn.execute(
        "SELECT g.app_id FROM games g"
        " LEFT JOIN (SELECT app_id, max(fetched_at) AS last FROM reviews GROUP BY app_id) r"
        " USING (app_id)"
        " WHERE g.app_id = ANY(%s)"
        " AND (r.last IS NULL OR r.last < now() - make_interval(days => %s))"
        " ORDER BY r.last NULLS FIRST, g.app_id LIMIT %s",
        (app_ids, max_age_days, limit),
    ).fetchall()
    return [r[0] for r in rows]


def snapshot_query(columns: list[str]) -> sql.Composed:
    """Builds the upsert for one snapshot row with the given columns.

    A column that comes in empty (None) keeps whatever was already saved for that day, so one
    source failing doesn't wipe out a number another run already got.

    Args:
        columns: game_snapshots columns to fill in. Must all be in SNAPSHOT_COLUMNS.

    Returns:
        The query, with placeholders for app_id, snapshot_date, then each column.

    Raises:
        ValueError: If a column isn't one the collector may write.
    """
    unknown = set(columns) - SNAPSHOT_COLUMNS
    if unknown or not columns:
        raise ValueError(f"Can't write these snapshot columns: {sorted(unknown) or 'none given'}")
    names = [sql.Identifier(c) for c in columns]
    updates = [
        sql.SQL("{c} = COALESCE(EXCLUDED.{c}, game_snapshots.{c})").format(c=n) for n in names
    ]
    return sql.SQL(
        "INSERT INTO game_snapshots (app_id, snapshot_date, {cols}) VALUES (%s, %s, {values})"
        " ON CONFLICT (app_id, snapshot_date) DO UPDATE SET {updates}, captured_at = now()"
    ).format(
        cols=sql.SQL(", ").join(names),
        values=sql.SQL(", ").join(sql.Placeholder() * len(columns)),
        updates=sql.SQL(", ").join(updates),
    )


def save_snapshot(
    conn: psycopg.Connection, app_id: int, day: date, values: Mapping[str, object]
) -> None:
    """Saves some of a game's numbers for one day, adding to anything already saved.

    Args:
        conn: An open database connection.
        app_id: Steam app ID.
        day: The snapshot's day (UTC).
        values: Column name to value. Empty values don't overwrite saved ones.

    Raises:
        ValueError: If a column isn't one the collector may write.
        psycopg.Error: If the query failed.
    """
    columns = sorted(values)
    conn.execute(snapshot_query(columns), (app_id, day, *(values[c] for c in columns)))


def save_peaks(conn: psycopg.Connection, app_id: int, peaks: Mapping[date, int]) -> None:
    """Saves a game's peak players for several days at once (one row per day).

    Other numbers already saved for those days stay as they are.

    Args:
        conn: An open database connection.
        app_id: Steam app ID.
        peaks: Day to the most players seen that day.

    Raises:
        psycopg.Error: If the query failed.
    """
    if not peaks:
        return
    conn.cursor().executemany(
        snapshot_query(["players_peak"]), [(app_id, day, peak) for day, peak in peaks.items()]
    )


def group_collected_today(conn: psycopg.Connection, slug: str) -> bool:
    """Checks whether today's player counts are already saved for a group.

    Args:
        conn: An open database connection.
        slug: The group's key.

    Returns:
        True if at least one of the group's games has a player count for today (UTC).
    """
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM game_snapshots s"
        " JOIN game_segments gs USING (app_id) JOIN segments sg USING (segment_id)"
        " WHERE sg.slug = %s AND s.snapshot_date = %s AND s.players_current IS NOT NULL)",
        (slug, utc_today()),
    ).fetchone()
    return bool(row and row[0])


def save_details(conn: psycopg.Connection, details: AppDetails) -> None:
    """Updates a game's store details (name, type, release date, genres, and so on).

    Args:
        conn: An open database connection.
        details: The store details.

    Raises:
        psycopg.Error: If the query failed.
    """
    conn.execute(
        "UPDATE games SET name = %s, app_type = %s, is_free = %s, release_date = %s,"
        " coming_soon = %s, developers = %s, publishers = %s, genres = %s, updated_at = now()"
        " WHERE app_id = %s",
        (
            details.name,
            details.app_type,
            details.is_free,
            details.release_date,
            details.coming_soon,
            list(details.developers),
            list(details.publishers),
            list(details.genres),
            details.app_id,
        ),
    )


def mark_unavailable(conn: psycopg.Connection, app_id: int) -> None:
    """Notes that a game has no store page, so we don't ask again until next week.

    Args:
        conn: An open database connection.
        app_id: Steam app ID.

    Raises:
        psycopg.Error: If the query failed.
    """
    conn.execute(
        "UPDATE games SET app_type = %s, updated_at = now() WHERE app_id = %s",
        (UNAVAILABLE, app_id),
    )


def replace_game_tags(
    cur: psycopg.Cursor,
    tag_weights: Mapping[int, Mapping[int, int]],
    tag_names: Mapping[int, str],
) -> None:
    """Swaps in the current top tags for some games, adding any new tag names first.

    Args:
        cur: An open cursor.
        tag_weights: App ID to (tag ID to weight). Each game's tags must be strongest first.
        tag_names: Tag ID to name. Tags missing from it get a placeholder name.

    Raises:
        psycopg.Error: If a query failed.
    """
    if not tag_weights:
        return
    tag_ids = sorted({tag for weights in tag_weights.values() for tag in weights})
    rows = [(tag, tag_names.get(tag, f"Tag {tag}")) for tag in tag_ids]
    cur.executemany(
        "INSERT INTO tags (tag_id, name) VALUES (%s, %s)"
        " ON CONFLICT (tag_id) DO UPDATE SET name = EXCLUDED.name, updated_at = now()",
        rows,
    )
    cur.execute("DELETE FROM game_tags WHERE app_id = ANY(%s)", (list(tag_weights),))
    cur.executemany(
        "INSERT INTO game_tags (app_id, tag_id, weight, tag_rank) VALUES (%s, %s, %s, %s)",
        [
            (app_id, tag, weight, rank)
            for app_id, weights in tag_weights.items()
            for rank, (tag, weight) in enumerate(weights.items(), start=1)
        ],
    )


def save_reviews(conn: psycopg.Connection, reviews: Iterable[Review]) -> None:
    """Saves reviews, skipping any we already have.

    Args:
        conn: An open database connection.
        reviews: The reviews.

    Raises:
        psycopg.Error: If the query failed.
    """
    rows = [
        (r.review_key, r.app_id, r.recommended, r.hours_on_record, r.posted_on, r.text)
        for r in reviews
    ]
    if not rows:
        return
    conn.cursor().executemany(
        "INSERT INTO reviews"
        " (review_key, app_id, recommended, hours_on_record, posted_on, review_text)"
        " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (review_key) DO NOTHING",
        rows,
    )


def prune_reviews(conn: psycopg.Connection, app_id: int, keep: int) -> None:
    """Keeps only a game's newest ``keep`` reviews, so the table doesn't grow forever.

    Args:
        conn: An open database connection.
        app_id: Steam app ID.
        keep: How many reviews to keep.

    Raises:
        psycopg.Error: If the query failed.
    """
    conn.execute(
        "DELETE FROM reviews WHERE app_id = %s AND review_key IN ("
        " SELECT review_key FROM reviews WHERE app_id = %s"
        " ORDER BY posted_on DESC NULLS LAST, fetched_at DESC OFFSET %s)",
        (app_id, app_id, keep),
    )
