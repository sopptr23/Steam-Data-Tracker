"""Keeps a catalog of every Steam game launched in the last 6 years, with its tags.

Checks match a game against this whole catalog instead of a few hundred store search results,
so they find the truly closest games. The first crawl reads the store's full game list, newest
first, until it reaches games older than 6 years (about 2,200 pages and an hour or so). It saves
its position after every page, so it can run in pieces. After that, a daily run adds the newest
releases.

Typical usage example:

  finished = crawl_all(steam, conn, today, keep_going=lambda: True)
  added = add_new_games(steam, conn, today)
  items = candidates(conn, (1716, 1662), today)
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import date, timedelta

import psycopg

from collector import jobs
from collector.steam import LIST_PAGE_SIZE, ReviewSummary, SteamClient, StoreItem

logger = logging.getLogger(__name__)

MAX_AGE_DAYS = round(6 * 365.25)  # Games older than this sold into a different market.
FULL_CRAWL_JOB = "catalog_full"
NEW_GAMES_JOB = "catalog_new"
NEW_GAMES_MAX_PAGES = 40  # A daily run stops here even if every page had new games.

ProgressFn = Callable[[str], None]


def _row(item: StoreItem, today: date) -> tuple[object, ...]:
    """Turns a store item into a catalog_games row.

    Args:
        item: The game.
        today: Today's date. A launch date after it counts as not out yet.

    Returns:
        The row's values, in the order upsert_items() inserts them.
    """
    launch = item.launch_date
    reviews = item.reviews
    return (
        item.app_id,
        item.name,
        launch,
        launch is None or launch > today,
        list(item.tag_weights),
        list(item.tag_weights.values()),
        reviews.review_count if reviews else 0,
        reviews.pct_positive if reviews else None,
    )


def upsert_items(conn: psycopg.Connection, items: Iterable[StoreItem], today: date) -> int:
    """Saves full games to the catalog, replacing what was saved before.

    Args:
        conn: Database connection.
        items: Store items. Anything that isn't a full game is skipped.
        today: Today's date.

    Returns:
        How many games were saved.
    """
    rows = [_row(item, today) for item in items if item.is_game and item.name]
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO catalog_games (app_id, name, launch_date, coming_soon, tag_ids,
                                       tag_weights, review_count, rating_pct)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (app_id) DO UPDATE
            SET name = EXCLUDED.name, launch_date = EXCLUDED.launch_date,
                coming_soon = EXCLUDED.coming_soon, tag_ids = EXCLUDED.tag_ids,
                tag_weights = EXCLUDED.tag_weights, review_count = EXCLUDED.review_count,
                rating_pct = EXCLUDED.rating_pct, updated_at = now()
            """,
            rows,
        )
    return len(rows)


def known_ids(conn: psycopg.Connection, app_ids: Iterable[int]) -> set[int]:
    """Finds which of these games are already in the catalog.

    Args:
        conn: Database connection.
        app_ids: Steam app IDs.

    Returns:
        The ones that are.
    """
    rows = conn.execute(
        "SELECT app_id FROM catalog_games WHERE app_id = ANY(%s)", (list(app_ids),)
    ).fetchall()
    return {row[0] for row in rows}


def _crawl_page(
    steam: SteamClient, conn: psycopg.Connection, start: int, today: date
) -> tuple[list[StoreItem], int]:
    """Reads one page of the store's newest-first game list and saves its games.

    Args:
        steam: The Steam client.
        conn: Database connection.
        start: Where the page starts.
        today: Today's date.

    Returns:
        (the page's games, how many app IDs the page listed).

    Raises:
        HttpError: If a request failed.
    """
    page = jobs.patiently(lambda: steam.list_by_release(start))
    items = list(jobs.patiently(lambda: steam.get_store_items(page.app_ids)).values())
    upsert_items(conn, items, today)
    return items, len(page.app_ids)


def _all_too_old(items: list[StoreItem], today: date) -> bool:
    """Checks whether a page has gone past the 6-year range.

    The list is sorted by full release date, so this uses that date, not the Early Access one.

    Args:
        items: The page's games.
        today: Today's date.

    Returns:
        True if every game with a release date came out more than 6 years ago.
    """
    released = [item.release_date for item in items if item.release_date]
    return bool(released) and max(released) < today - timedelta(days=MAX_AGE_DAYS)


def crawl_all(
    steam: SteamClient,
    conn: psycopg.Connection,
    today: date,
    keep_going: Callable[[], bool],
    on_progress: ProgressFn = lambda _: None,
) -> bool:
    """Runs (or carries on with) the first full crawl of the store's game list.

    Args:
        steam: The Steam client.
        conn: Database connection.
        today: Today's date.
        keep_going: Called before each page. Return False to stop for now; the position is
            saved, so the next call picks up from there.
        on_progress: Called with a short status line after each page.

    Returns:
        True once the crawl is completely done.

    Raises:
        HttpError: If a request failed. The position is saved up to the last full page.
    """
    state = jobs.get_state(conn, FULL_CRAWL_JOB)
    start = state.cursor
    while not state.finished and keep_going():
        items, listed = _crawl_page(steam, conn, start, today)
        start += LIST_PAGE_SIZE
        done = listed == 0 or _all_too_old(items, today)
        jobs.save_progress(conn, FULL_CRAWL_JOB, start, done)
        on_progress(f"Building the game catalog: {start:,} games read")
        if done:
            logger.info("Catalog crawl finished after %d games", start)
            return True
    return state.finished


def is_ready(conn: psycopg.Connection) -> bool:
    """Checks whether the first full crawl is done, so checks can rely on the catalog.

    Args:
        conn: Database connection.

    Returns:
        True if it is.
    """
    return jobs.get_state(conn, FULL_CRAWL_JOB).finished


def add_new_games(
    steam: SteamClient, conn: psycopg.Connection, today: date, on_progress: ProgressFn
) -> int:
    """Adds the newest releases, reading the newest-first list until a page has nothing new.

    Games on those pages that were already saved get their tags and reviews updated too.

    Args:
        steam: The Steam client.
        conn: Database connection.
        today: Today's date.
        on_progress: Called with a short status line after each page.

    Returns:
        How many games were new.

    Raises:
        HttpError: If a request failed.
    """
    added = 0
    for page_number in range(NEW_GAMES_MAX_PAGES):
        start = page_number * LIST_PAGE_SIZE
        page = jobs.patiently(lambda start=start: steam.list_by_release(start))
        new = set(page.app_ids) - known_ids(conn, page.app_ids)
        found = jobs.patiently(lambda ids=page.app_ids: steam.get_store_items(ids))
        upsert_items(conn, found.values(), today)
        added += len(new)
        on_progress(f"Adding new releases to the catalog: {added} so far")
        if not new or not page.app_ids:
            break
    return added


def _item(row: tuple[object, ...]) -> StoreItem:
    """Turns a catalog_games row back into a StoreItem.

    Args:
        row: (app_id, name, launch_date, tag_ids, tag_weights, review_count, rating_pct).

    Returns:
        The item, as a full game whose release date is its launch date.
    """
    app_id, name, launch, tag_ids, weights, review_count, rating = row
    reviews = (
        ReviewSummary(review_count, rating, "") if review_count and rating is not None else None
    )
    return StoreItem(
        app_id=app_id,
        name=name,
        tag_weights=dict(zip(tag_ids, weights, strict=True)),
        reviews=reviews,
        release_date=launch,
        item_type=0,
    )


def candidates(
    conn: psycopg.Connection, tag_ids: Iterable[int], today: date, min_age_days: int
) -> list[StoreItem]:
    """Gets catalog games that launched in the comparison range and share a search tag.

    Args:
        conn: Database connection.
        tag_ids: The tags to look for. A game needs at least one of them.
        today: Today's date.
        min_age_days: How long ago a game must have launched, at least.

    Returns:
        The games, as StoreItems ready for scoring.
    """
    rows = conn.execute(
        """
        SELECT app_id, name, launch_date, tag_ids, tag_weights, review_count, rating_pct
          FROM catalog_games
         WHERE launch_date BETWEEN %s AND %s
           AND tag_ids && %s
        """,
        (
            today - timedelta(days=MAX_AGE_DAYS),
            today - timedelta(days=min_age_days),
            list(tag_ids),
        ),
    ).fetchall()
    return [_item(row) for row in rows]


def count(conn: psycopg.Connection) -> int:
    """Counts the games in the catalog.

    Args:
        conn: Database connection.

    Returns:
        How many there are.
    """
    return int(conn.execute("SELECT count(*) FROM catalog_games").fetchone()[0])
