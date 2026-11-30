"""The web API behind the app's pages.

The Vite page in web/ calls these routes. Everything that needs the database or Steam happens
here, so the database password never reaches the browser.

Routes:

  GET    /api/groups                     Cards for the groups page.
  GET    /api/search?q=...               Search Steam for games by name (full games only).
  GET    /api/games?ids=1,2,3            Rating and review count for specific games.
  POST   /api/groups                     Make a group, or update one (takes about 30 seconds).
                                         Then collects its numbers in the background.
  GET    /api/groups/{slug}              Everything on a group's page. If today's numbers
                                         aren't in yet, starts collecting them too.
  GET    /api/groups/{slug}/export.csv   The group's games as a CSV file.
  DELETE /api/groups/{slug}              Delete a group.

Typical usage example:

  .venv/Scripts/python -m uvicorn api.main:app --port 8000
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from dataclasses import asdict
from typing import Annotated

import psycopg
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from api.refresh import Refresher
from collector import dashboard, db, groups, similarity, store
from collector.http_client import HttpClient, HttpError
from collector.steam import SearchHit, SteamClient, StoreItem

logger = logging.getLogger(__name__)

SEARCH_LIMIT = 10
TAG_NAMES_TTL_SECONDS = 24 * 60 * 60

app = FastAPI(title="Steam Data Tracker API")

_http: HttpClient | None = None
_steam: SteamClient | None = None
_tag_names: tuple[float, dict[int, str]] | None = None
refresher = Refresher()  # Collects a group's numbers right after it's saved.


class GameSummary(BaseModel):
    """A game as shown in search results and the "Your picks" list."""

    app_id: int
    name: str
    price_cents: int | None = None
    discount_pct: int | None = None
    currency: str | None = None
    rating_pct: int | None = None
    review_count: int | None = None


class GroupRequest(BaseModel):
    """What the new-group page sends to make or update a group."""

    name: str = Field(min_length=1, max_length=80)
    seed_app_ids: list[int] = Field(
        min_length=similarity.MIN_SEEDS, max_length=similarity.MAX_SEEDS
    )
    required_tag_ids: list[int] = Field(default_factory=list)
    excluded_tag_ids: list[int] = Field(default_factory=list)
    max_games: int = similarity.DEFAULT_MAX_GAMES
    slug: str | None = None


def get_http() -> HttpClient:
    """Gets the one HTTP client the whole API shares.

    Sharing it means Steam's rate limits hold across page requests and background collecting.

    Returns:
        The HTTP client.
    """
    global _http  # noqa: PLW0603 - one shared client for the whole process
    if _http is None:
        _http = HttpClient()
    return _http


def get_steam() -> SteamClient:
    """Gets the one Steam client the whole API shares, built on the shared HTTP client.

    Returns:
        The Steam client.
    """
    global _steam  # noqa: PLW0603 - one shared client for the whole process
    if _steam is None:
        _steam = SteamClient(get_http())
    return _steam


def get_conn() -> Iterator[psycopg.Connection]:
    """Opens a database connection for one request and closes it afterwards.

    Yields:
        An open autocommit connection.

    Raises:
        db.MissingDatabaseUrlError: If DATABASE_URL isn't set.
        psycopg.Error: If it couldn't connect.
    """
    with db.connect(db.database_url()) as conn:
        yield conn


Steam = Annotated[SteamClient, Depends(get_steam)]
Conn = Annotated[psycopg.Connection, Depends(get_conn)]


def tag_names(steam: SteamClient) -> dict[int, str]:
    """Gets all Steam tag names, asking Steam at most once a day.

    Args:
        steam: The Steam client.

    Returns:
        Tag ID to tag name.

    Raises:
        HttpError: If Steam didn't answer.
    """
    global _tag_names  # noqa: PLW0603 - small in-memory cache
    if _tag_names is None or time.monotonic() - _tag_names[0] > TAG_NAMES_TTL_SECONDS:
        _tag_names = (time.monotonic(), steam.get_tag_names())
    return _tag_names[1]


@app.exception_handler(HttpError)
async def steam_error(request: Request, exc: HttpError) -> JSONResponse:
    """Turns a failed Steam request into a 502 with a short message.

    Args:
        request: The request that failed.
        exc: The error.

    Returns:
        The error response.
    """
    logger.warning("Steam request failed during %s: %s", request.url.path, exc)
    return JSONResponse({"detail": f"Steam didn't answer: {exc}"}, status_code=502)


@app.exception_handler(psycopg.Error)
async def database_error(request: Request, exc: psycopg.Error) -> JSONResponse:
    """Turns a database error into a 500, with the connection string hidden.

    Args:
        request: The request that failed.
        exc: The error.

    Returns:
        The error response.
    """
    message = db.redact(str(exc), db.database_url())
    logger.error("Database error during %s: %s", request.url.path, message)
    return JSONResponse({"detail": f"Database error: {message}"}, status_code=500)


@app.exception_handler(db.MissingDatabaseUrlError)
async def missing_database_url(request: Request, exc: db.MissingDatabaseUrlError) -> JSONResponse:
    """Explains that DATABASE_URL needs to be set.

    Args:
        request: The request that failed.
        exc: The error.

    Returns:
        The error response.
    """
    return JSONResponse({"detail": str(exc)}, status_code=500)


def summarize(
    app_id: int, name: str, item: StoreItem | None, hit: SearchHit | None = None
) -> GameSummary:
    """Combines what we know about a game into one GameSummary.

    Args:
        app_id: Steam app ID.
        name: Game name to fall back on.
        item: Its tags and rating from GetItems, if we have them.
        hit: Its search result (which has the price), if we have it.

    Returns:
        The summary.
    """
    price = hit.price if hit else None
    reviews = item.reviews if item else None
    return GameSummary(
        app_id=app_id,
        name=item.name if item and item.name else name,
        price_cents=price.final_cents if price else None,
        discount_pct=price.discount_pct if price else None,
        currency=price.currency if price else None,
        rating_pct=reviews.pct_positive if reviews else None,
        review_count=reviews.review_count if reviews else None,
    )


@app.get("/api/groups")
def list_groups(conn: Conn) -> list[dict[str, object]]:
    """Gets the cards for the groups page.

    Args:
        conn: Database connection.

    Returns:
        One card per group.
    """
    return [asdict(card) for card in dashboard.group_cards(conn)]


@app.get("/api/search")
def search(
    steam: Steam, q: Annotated[str, Query(min_length=1, max_length=100)]
) -> list[GameSummary]:
    """Searches Steam by game name, keeping only full games.

    Args:
        steam: The Steam client.
        q: What to search for.

    Returns:
        Up to 10 games, best match first.
    """
    hits = steam.search_games(q, limit=SEARCH_LIMIT)
    items = steam.get_store_items(hit.app_id for hit in hits)
    return [
        summarize(hit.app_id, hit.name, items.get(hit.app_id), hit)
        for hit in hits
        if items.get(hit.app_id) is None or items[hit.app_id].is_game
    ]


@app.get("/api/games")
def games(
    steam: Steam, ids: Annotated[str, Query(pattern=r"^\d+(,\d+){0,49}$")]
) -> list[GameSummary]:
    """Gets ratings and review counts for specific games, like the picks of a saved group.

    Args:
        steam: The Steam client.
        ids: Comma-separated app IDs.

    Returns:
        One summary per game Steam knows, in the order asked for.
    """
    app_ids = [int(part) for part in ids.split(",")]
    items = steam.get_store_items(app_ids)
    return [summarize(a, items[a].name, items[a]) for a in app_ids if a in items]


def _group_exists(conn: psycopg.Connection, slug: str) -> bool:
    """Checks whether a group with this slug is saved.

    Args:
        conn: Database connection.
        slug: The group's key.

    Returns:
        True if it exists.
    """
    return conn.execute("SELECT 1 FROM segments WHERE slug = %s", (slug,)).fetchone() is not None


def _pick_slug(conn: psycopg.Connection, body: GroupRequest) -> str:
    """Works out which slug to save under, for a new group or an edited one.

    Args:
        conn: Database connection.
        body: The request.

    Returns:
        The slug.

    Raises:
        HTTPException: 404 if the group being edited is gone, 409 if a new group's name is
            already taken, or 422 if the name has no letters or numbers.
    """
    if body.slug:
        if not _group_exists(conn, body.slug):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "That group doesn't exist anymore.")
        return body.slug
    try:
        slug = groups.slugify(body.name)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    if _group_exists(conn, slug):
        raise HTTPException(
            status.HTTP_409_CONFLICT, f'There\'s already a group called "{body.name}".'
        )
    return slug


@app.post("/api/groups", status_code=status.HTTP_201_CREATED)
def save_group(
    body: GroupRequest, conn: Conn, steam: Steam, background: BackgroundTasks
) -> dict[str, str]:
    """Makes a group (or updates one), finding the most similar games first.

    After answering, it collects the group's numbers in the background, so the group's page
    fills in by itself.

    Args:
        body: The group's name, seeds, and options. Include ``slug`` to update a group.
        conn: Database connection.
        steam: The Steam client.
        background: Where to queue the collecting that runs after the answer is sent.

    Returns:
        {"slug": ...} for the saved group.

    Raises:
        HTTPException: 404, 409 or 422 if the request can't be saved as asked.
    """
    slug = _pick_slug(conn, body)
    try:
        settings = similarity.GroupSettings(
            seed_app_ids=tuple(body.seed_app_ids),
            required_tag_ids=tuple(body.required_tag_ids),
            excluded_tag_ids=tuple(body.excluded_tag_ids),
            max_games=body.max_games,
        )
        names = tag_names(steam)
        preview = similarity.build_preview(steam, settings, names)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    with conn.transaction():
        groups.save_group(conn, slug=slug, name=body.name.strip(), preview=preview, tag_names=names)
    logger.info("Saved group %s with %d games", slug, len(preview.matches))
    refresher.mark_waiting(slug)
    background.add_task(refresher.refresh, slug, steam, get_http())
    return {"slug": slug}


def _page_or_404(conn: psycopg.Connection, slug: str) -> dashboard.GroupPage:
    """Gets a group's page, or stops with a 404.

    Args:
        conn: Database connection.
        slug: The group's key.

    Returns:
        The page.

    Raises:
        HTTPException: 404 if there's no such group.
    """
    page = dashboard.group_page(conn, slug)
    if page is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No group with that name.")
    return page


def start_refresh_if_stale(
    conn: psycopg.Connection, slug: str, steam: SteamClient, background: BackgroundTasks
) -> None:
    """Starts collecting a group in the background if today's numbers aren't saved yet.

    So opening a group adds today's numbers on top of the days already saved, even when the
    daily scheduled run hasn't happened.

    Args:
        conn: Database connection.
        slug: The group's key.
        steam: The Steam client.
        background: Where to queue the collecting that runs after the answer is sent.
    """
    if refresher.status(slug) is None and not store.group_collected_today(conn, slug):
        refresher.mark_waiting(slug)
        background.add_task(refresher.refresh, slug, steam, get_http())


@app.get("/api/groups/{slug}")
def group_page(
    slug: str, conn: Conn, steam: Steam, background: BackgroundTasks
) -> dict[str, object]:
    """Gets everything on a group's page, and starts collecting today's numbers if needed.

    Args:
        slug: The group's key.
        conn: Database connection.
        steam: The Steam client.
        background: Where to queue collecting if today's numbers aren't in yet.

    Returns:
        The page data, plus "refreshing": what the background collecting is doing for this
        group right now ("waiting", a step name like "players" or "reviews"), or None.
    """
    page = _page_or_404(conn, slug).to_dict()
    start_refresh_if_stale(conn, slug, steam, background)
    page["refreshing"] = refresher.status(slug)
    return page


@app.get("/api/groups/{slug}/export.csv")
def export_csv(slug: str, conn: Conn) -> Response:
    """Downloads the group's games and their latest numbers as a CSV file.

    Args:
        slug: The group's key.
        conn: Database connection.

    Returns:
        The CSV file.
    """
    page = _page_or_404(conn, slug)
    return Response(
        dashboard.games_csv(page.games),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{page.slug}.csv"'},
    )


@app.delete("/api/groups/{slug}", status_code=status.HTTP_204_NO_CONTENT)
def delete_group(slug: str, conn: Conn) -> None:
    """Deletes a group. The games and their numbers stay.

    Args:
        slug: The group's key.
        conn: Database connection.

    Raises:
        HTTPException: 404 if there's no such group.
    """
    row = conn.execute("SELECT segment_id FROM segments WHERE slug = %s", (slug,)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No group with that name.")
    with conn.transaction():
        groups.delete_group(conn, row[0])
