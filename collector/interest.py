"""Records how much attention games get: Steam followers and most-wishlisted rank, per day.

Steam doesn't publish wishlist counts. Two public numbers come close:

- Followers: every game's community page shows how many users follow it. Followers move
  closely with wishlists.
- Wishlist rank: the store's "most wishlisted" list puts every upcoming game in order. It gives
  a position, not a count.

Both are only "as of today", so they're recorded every day. Once recorded upcoming games launch,
their followers before launch can be compared with how they did. Followers are read daily for
the top wishlisted games and for every tracked or checked game, and weekly for other upcoming
games, since each read takes about 3 seconds.

Typical usage example:

  ranked = collect_wishlist_ranks(steam, conn, today)
  collect_followers(http, conn, follower_targets(conn, today), today)
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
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
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[int, bool]:
    """Reads and saves follower counts.

    One game failing never stops the rest, except when Steam Community says "too many
    requests". Then it waits (see jobs.patiently()), and if Steam still refuses, it stops for
    now: going on would only keep the limit going. Games not saved today get read next time.

    Args:
        http: The shared HttpClient.
        conn: Database connection.
        app_ids: The games to read.
        today: Today's date.
        keep_going: Called before each game. Return False to stop for now; games already
            saved today are skipped next time.
        on_progress: Called with a short status line as it goes.
        sleep: Waits the given number of seconds (swapped out in tests).

    Returns:
        (how many counts were saved, whether it got through the whole list). Games without a
        community page have no count, so they don't stop the list from counting as done.
    """
    targets = list(app_ids)
    saved = 0
    for number, app_id in enumerate(targets, start=1):
        if not keep_going():
            return saved, False
        on_progress(f"Reading followers: {number:,} of {len(targets):,} games")
        try:
            followers = jobs.patiently(
                lambda app_id=app_id: community.fetch_follower_count(http, app_id), sleep=sleep
            )
        except HttpError as exc:
            if exc.status == jobs.TOO_MANY_REQUESTS:
                logger.warning("Steam Community keeps refusing; stopping followers for now")
                return saved, False
            logger.warning("Skipped followers for app %d: %s", app_id, exc)
            continue
        if followers is not None:
            save_followers(conn, app_id, followers, today)
            saved += 1
    return saved, True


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


# Rules of thumb for games that aren't out yet, from people who study Steam sales. They're rough
# and vary a lot between games; they get replaced once enough recorded games have launched to
# learn the real numbers.
WISHLISTS_PER_FOLLOWER = (5, 10, 15)  # Low, likely, high.
FIRST_WEEK_BUY_SHARE = 0.10  # About this share of wishlists buy in the launch week.
SALES_PER_REVIEW = (60, 45, 30)  # Low uses the most sales per review.
RANK_WINDOW = 25  # Games this many places above and below count as "ranked about the same".
MIN_RANK_NEIGHBORS = 5


@dataclass(frozen=True)
class Estimate:
    """A rough guess at a game's reviews in its launch week, from rules of thumb.

    Attributes:
        basis: "followers" (the game's own) or "wishlist rank" (the median followers of games
            ranked about the same).
        followers: The follower count the estimate starts from.
        wishlists_low: The low end of the wishlist guess.
        wishlists_high: The high end of the wishlist guess.
        low: First-week reviews, low end.
        mid: First-week reviews, most likely.
        high: First-week reviews, high end.
        rank_from: For "wishlist rank": the highest-ranked neighbor used.
        rank_to: For "wishlist rank": the lowest-ranked neighbor used.
        neighbors: For "wishlist rank": how many neighbors had a follower count.
    """

    basis: str
    followers: int
    wishlists_low: int
    wishlists_high: int
    low: int
    mid: int
    high: int
    rank_from: int | None = None
    rank_to: int | None = None
    neighbors: int | None = None


def estimate_from_followers(followers: int, basis: str = "followers", **extra: int) -> Estimate:
    """Guesses launch-week reviews from a follower count, using the rules of thumb above.

    Args:
        followers: The follower count.
        basis: What the count is: "followers" or "wishlist rank".
        **extra: rank_from, rank_to and neighbors, for a "wishlist rank" estimate.

    Returns:
        The estimate.
    """
    reviews = [
        round(followers * per * FIRST_WEEK_BUY_SHARE / sales)
        for per, sales in zip(WISHLISTS_PER_FOLLOWER, SALES_PER_REVIEW, strict=True)
    ]
    return Estimate(
        basis,
        followers,
        followers * WISHLISTS_PER_FOLLOWER[0],
        followers * WISHLISTS_PER_FOLLOWER[-1],
        *reviews,
        **extra,
    )


def followers_near_rank(
    conn: psycopg.Connection, app_id: int, rank: int
) -> tuple[int, int, int, int] | None:
    """Finds the median followers of the games ranked about the same on the wishlist list.

    Args:
        conn: Database connection.
        app_id: The game itself, which is left out.
        rank: Its newest wishlist rank.

    Returns:
        (median followers, highest rank used, lowest rank used, how many games), or None if
        fewer than MIN_RANK_NEIGHBORS nearby games have a follower count yet.
    """
    row = conn.execute(
        """
        SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY f.followers), min(w.rank),
               max(w.rank), count(*)
          FROM wishlist_ranks w
          JOIN LATERAL (SELECT followers FROM follower_snapshots s WHERE s.app_id = w.app_id
                         ORDER BY s.snapshot_date DESC LIMIT 1) f ON true
         WHERE w.snapshot_date = (SELECT max(snapshot_date) FROM wishlist_ranks)
           AND w.rank BETWEEN %s AND %s
           AND w.app_id <> %s
        """,
        (max(rank - RANK_WINDOW, 1), rank + RANK_WINDOW, app_id),
    ).fetchone()
    if row is None or row[3] < MIN_RANK_NEIGHBORS:
        return None
    return round(row[0]), row[1], row[2], row[3]


def estimates(
    conn: psycopg.Connection, app_id: int, attention: Mapping[str, object]
) -> list[dict[str, object]]:
    """Makes the launch-week review estimates for a game, as plain data.

    Args:
        conn: Database connection.
        app_id: Steam app ID.
        attention: What latest() returned for the game.

    Returns:
        What launch_estimates() returns, as dicts.
    """
    return [asdict(estimate) for estimate in launch_estimates(conn, app_id, attention)]


def combined_launch_week(found: Sequence[Estimate]) -> tuple[int, int, int] | None:
    """Puts the launch-week estimates together into one guess.

    With both a followers and a wishlist rank estimate, each end is their average on a log
    scale (the geometric mean), so one estimate twice as big as the other pulls the result up
    by the same share that one half as big pulls it down.

    Args:
        found: The estimates from launch_estimates().

    Returns:
        (low, likely, high) launch-week reviews, or None if there are no estimates.
    """
    if not found:
        return None
    ends = zip(*((e.low, e.mid, e.high) for e in found), strict=True)
    low, mid, high = (round(math.prod(values) ** (1 / len(values))) for values in ends)
    return low, mid, high


def launch_estimates(
    conn: psycopg.Connection, app_id: int, attention: Mapping[str, object]
) -> list[Estimate]:
    """Makes the launch-week review estimates for a game: from its followers and its rank.

    Args:
        conn: Database connection.
        app_id: Steam app ID.
        attention: What latest() returned for the game.

    Returns:
        Up to two estimates: "followers" first, then "wishlist rank".
    """
    found = []
    followers = attention.get("followers")
    if isinstance(followers, int) and followers > 0:
        found.append(estimate_from_followers(followers))
    rank = attention.get("wishlist_rank")
    near = followers_near_rank(conn, app_id, rank) if isinstance(rank, int) else None
    if near is not None:
        median, rank_from, rank_to, neighbors = near
        found.append(
            estimate_from_followers(
                median,
                "wishlist rank",
                rank_from=rank_from,
                rank_to=rank_to,
                neighbors=neighbors,
            )
        )
    return found
