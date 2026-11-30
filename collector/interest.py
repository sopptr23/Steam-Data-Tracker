"""Records how much attention games get: Steam followers and most-wishlisted rank, per day.

Steam doesn't publish wishlist counts. Two public numbers come close:

- Followers: every game's community page shows how many users follow it. Followers move
  closely with wishlists.
- Wishlist rank: the store's "most wishlisted" list puts every upcoming game in order. It gives
  a position, not a count.

Both are only "as of today", so they're recorded every day. Once recorded upcoming games launch,
their followers before launch can be compared with how they did. Followers are read daily for
the top wishlisted games and for every tracked or checked game, and weekly for other upcoming
games, since each read takes about 1.5 seconds.

Typical usage example:

  ranked = collect_wishlist_ranks(steam, conn, today)
  collect_followers(http, conn, follower_targets(conn, today), today)
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import date, timedelta

import psycopg

from collector import catalog, community, jobs
from collector.http_client import HttpClient, HttpError
from collector.steam import LIST_PAGE_SIZE, SteamClient

logger = logging.getLogger(__name__)

TOP_DAILY = 1000  # The most wishlisted games get their followers read every day.
WEEKLY_DAYS = 7  # Other upcoming games get theirs read once a week.
MAX_WISHLIST_PAGES = 300  # A safety stop, well past the ~110 pages the list has.

ProgressFn = Callable[[str], None]


def read_wishlist_order(steam: SteamClient, on_progress: ProgressFn) -> list[int]:
    """Reads the store's whole most-wishlisted list of upcoming games.

    Args:
        steam: The Steam client.
        on_progress: Called with a short status line after each page.

    Returns:
        App IDs, most wishlisted first, with no repeats.

    Raises:
        HttpError: If a request failed.
    """
    ranked: dict[int, None] = {}
    for page_number in range(MAX_WISHLIST_PAGES):
        start = page_number * LIST_PAGE_SIZE
        page = jobs.patiently(lambda start=start: steam.most_wishlisted(start))
        ranked.update(dict.fromkeys(page.app_ids))
        on_progress(f"Reading the most wishlisted list: {len(ranked):,} games")
        if not page.app_ids or (page_number + 1) * LIST_PAGE_SIZE >= page.total_count:
            break
    return list(ranked)


def save_ranks(conn: psycopg.Connection, ranked: list[int], today: date) -> None:
    """Saves today's most-wishlisted positions.

    Args:
        conn: Database connection.
        ranked: App IDs, most wishlisted first.
        today: Today's date.
    """
    rows = [(app_id, today, rank, len(ranked)) for rank, app_id in enumerate(ranked, start=1)]
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO wishlist_ranks (app_id, snapshot_date, rank, out_of)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (app_id, snapshot_date) DO UPDATE
            SET rank = EXCLUDED.rank, out_of = EXCLUDED.out_of
            """,
            rows,
        )


def collect_wishlist_ranks(
    steam: SteamClient,
    conn: psycopg.Connection,
    today: date,
    on_progress: ProgressFn = lambda _: None,
) -> list[int]:
    """Reads and saves today's most-wishlisted list, and adds new upcoming games to the catalog.

    Args:
        steam: The Steam client.
        conn: Database connection.
        today: Today's date.
        on_progress: Called with a short status line as it goes.

    Returns:
        App IDs, most wishlisted first.

    Raises:
        HttpError: If a request failed.
    """
    ranked = read_wishlist_order(steam, on_progress)
    if not ranked:
        return ranked
    save_ranks(conn, ranked, today)
    known = catalog.known_ids(conn, ranked)
    missing = [app_id for app_id in ranked if app_id not in known]
    if missing:
        on_progress(f"Adding {len(missing):,} upcoming games to the catalog")
        catalog.upsert_items(conn, steam.get_store_items(missing).values(), today)
    logger.info("Saved wishlist ranks for %d upcoming games", len(ranked))
    return ranked


def follower_targets(conn: psycopg.Connection, today: date) -> list[int]:
    """Lists the games whose followers should be read today and haven't been yet.

    Daily: the top TOP_DAILY most wishlisted, every game in a group, and every checked Steam
    game. Weekly: the other upcoming games on today's wishlist list.

    Args:
        conn: Database connection.
        today: Today's date.

    Returns:
        App IDs, daily ones first, each once.
    """
    rows = conn.execute(
        """
        WITH daily AS (
            SELECT app_id, 0 AS pass FROM wishlist_ranks WHERE snapshot_date = %(today)s
                                                            AND rank <= %(top)s
            UNION SELECT DISTINCT app_id, 0 FROM game_segments
            UNION SELECT DISTINCT app_id, 0 FROM checks WHERE app_id IS NOT NULL
        ), weekly AS (
            SELECT w.app_id, 1 AS pass FROM wishlist_ranks w
             WHERE w.snapshot_date = %(today)s AND w.rank > %(top)s
               AND NOT EXISTS (SELECT 1 FROM follower_snapshots f
                                WHERE f.app_id = w.app_id AND f.snapshot_date > %(week_ago)s)
        )
        SELECT app_id, min(pass) FROM (SELECT * FROM daily UNION ALL SELECT * FROM weekly) t
         WHERE NOT EXISTS (SELECT 1 FROM follower_snapshots f
                            WHERE f.app_id = t.app_id AND f.snapshot_date = %(today)s)
         GROUP BY app_id
         ORDER BY min(pass), app_id
        """,
        {"today": today, "top": TOP_DAILY, "week_ago": today - timedelta(days=WEEKLY_DAYS)},
    ).fetchall()
    return [row[0] for row in rows]


def save_followers(conn: psycopg.Connection, app_id: int, followers: int, today: date) -> None:
    """Saves (or replaces) a game's follower count for today.

    Args:
        conn: Database connection.
        app_id: Steam app ID.
        followers: The count.
        today: Today's date.
    """
    conn.execute(
        """
        INSERT INTO follower_snapshots (app_id, snapshot_date, followers) VALUES (%s, %s, %s)
        ON CONFLICT (app_id, snapshot_date) DO UPDATE SET followers = EXCLUDED.followers
        """,
        (app_id, today, followers),
    )


def collect_followers(
    http: HttpClient,
    conn: psycopg.Connection,
    app_ids: Iterable[int],
    today: date,
    keep_going: Callable[[], bool] = lambda: True,
    on_progress: ProgressFn = lambda _: None,
) -> int:
    """Reads and saves follower counts. One game failing never stops the rest.

    Args:
        http: The shared HttpClient.
        conn: Database connection.
        app_ids: The games to read.
        today: Today's date.
        keep_going: Called before each game. Return False to stop for now; games already
            saved today are skipped next time.
        on_progress: Called with a short status line as it goes.

    Returns:
        How many counts were saved.
    """
    targets = list(app_ids)
    saved = 0
    for number, app_id in enumerate(targets, start=1):
        if not keep_going():
            break
        on_progress(f"Reading followers: {number:,} of {len(targets):,} games")
        try:
            followers = community.fetch_follower_count(http, app_id)
        except HttpError as exc:
            logger.warning("Skipped followers for app %d: %s", app_id, exc)
            continue
        if followers is not None:
            save_followers(conn, app_id, followers, today)
            saved += 1
    return saved


def latest(conn: psycopg.Connection, app_id: int) -> dict[str, object]:
    """Gets a game's newest follower count and wishlist rank, with the count a week before.

    Args:
        conn: Database connection.
        app_id: Steam app ID.

    Returns:
        {"followers", "followers_on", "followers_week_ago", "wishlist_rank",
        "wishlist_out_of", "rank_on"}. Values are None when nothing is saved.
    """
    follow = conn.execute(
        """
        SELECT f.followers, f.snapshot_date,
               (SELECT followers FROM follower_snapshots p
                 WHERE p.app_id = f.app_id AND p.snapshot_date <= f.snapshot_date - 7
                 ORDER BY p.snapshot_date DESC LIMIT 1)
          FROM follower_snapshots f WHERE f.app_id = %s
         ORDER BY f.snapshot_date DESC LIMIT 1
        """,
        (app_id,),
    ).fetchone() or (None, None, None)
    rank = conn.execute(
        "SELECT rank, out_of, snapshot_date FROM wishlist_ranks WHERE app_id = %s "
        "ORDER BY snapshot_date DESC LIMIT 1",
        (app_id,),
    ).fetchone() or (None, None, None)
    return {
        "followers": follow[0],
        "followers_on": follow[1].isoformat() if follow[1] else None,
        "followers_week_ago": follow[2],
        "wishlist_rank": rank[0],
        "wishlist_out_of": rank[1],
        "rank_on": rank[2].isoformat() if rank[2] else None,
    }
