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
  GET    /api/tags                       All Steam tag names, for picking an idea's tags.
  GET    /api/jobs                       What the daily background jobs are doing.
  GET    /api/checks                     Past checks, newest first.
  POST   /api/checks                     Start a check of a Steam game or an idea. It runs in
                                         the background (a minute or two).
  GET    /api/checks/{id}                A check's status, current step, and result.
  GET    /api/checks/{id}/actuals        A checked Steam game's real review totals so
                                         far, to score its forecast against.
  DELETE /api/checks/{id}                Delete a check.

Typical usage example:

  .venv/Scripts/python -m uvicorn api.main:app --port 8000
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated

import psycopg
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from api.checks import CheckRunner
from api.daily_jobs import DailyJobs
from api.refresh import Refresher
from collector import (
    catalog,
    checks,
    comparables,
    dashboard,
    db,
    groups,
    interest,
    similarity,
    store,
)
from collector.comparables import Target
from collector.http_client import HttpClient, HttpError
from collector.steam import SearchHit, SteamClient, StoreItem

logger = logging.getLogger(__name__)

SEARCH_LIMIT = 10
TAG_NAMES_TTL_SECONDS = 24 * 60 * 60


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Starts today's background jobs when the API starts, if they haven't run today.

    Args:
        _: The app (not needed).

    Yields:
        Nothing; the app runs while this is paused.
    """
    daily_jobs.start_if_needed(get_steam(), get_http())
    yield


app = FastAPI(title="Steam Data Tracker API", lifespan=lifespan)

_http: HttpClient | None = None
_steam: SteamClient | None = None
_tag_names: tuple[float, dict[int, str]] | None = None
refresher = Refresher()  # Collects a group's numbers right after it's saved.
check_runner = CheckRunner()  # Runs checks in the background, one at a time.
# Collects followers, wishlist ranks and the catalog once a day, pausing for checks and groups.
daily_jobs = DailyJobs(is_busy=lambda: check_runner.busy() or refresher.busy())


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


class CheckBody(BaseModel):
    """What the new-check page sends: a Steam game's app ID, or an idea's tags and price."""

    app_id: int | None = Field(default=None, gt=0)
    name: str | None = Field(default=None, max_length=80)
    tag_ids: list[int] = Field(default_factory=list, max_length=comparables.MAX_CONCEPT_TAGS)
    price_cents: int | None = Field(default=None, ge=0, le=100_000)
    release_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    same_price_band: bool = False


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
def list_groups(conn: Conn, steam: Steam) -> list[dict[str, object]]:
    """Gets the cards for the groups page, and starts today's jobs if it's a new day.

    Args:
        conn: Database connection.
        steam: The Steam client.

    Returns:
        One card per group.
    """
    daily_jobs.start_if_needed(steam, get_http())
    return [asdict(card) for card in dashboard.group_cards(conn)]


@app.get("/api/jobs")
def job_status(conn: Conn) -> dict[str, object]:
    """Says what the daily background jobs are doing, for the line on the home page.

    Args:
        conn: Database connection.

    Returns:
        {"running", "steps" (one status line per running job), "catalog_games",
        "catalog_ready"}.
    """
    return {
        "running": daily_jobs.running(),
        "steps": daily_jobs.status(),
        "catalog_games": catalog.count(conn),
        "catalog_ready": catalog.is_ready(conn),
    }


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


@app.get("/api/tags")
def list_tags(steam: Steam) -> list[dict[str, object]]:
    """Gets every Steam tag, for picking an idea's tags.

    Args:
        steam: The Steam client.

    Returns:
        {"tag_id", "name"} for each tag, sorted by name.
    """
    names = tag_names(steam)
    return [
        {"tag_id": tag, "name": name}
        for tag, name in sorted(names.items(), key=lambda pair: pair[1].lower())
    ]


def _concept_name(body: CheckBody, names: Mapping[int, str]) -> str:
    """Picks the name for an idea: the one typed in, or its first three tags.

    Args:
        body: The request.
        names: Tag ID to name.

    Returns:
        The name.
    """
    typed = (body.name or "").strip()
    return typed or ", ".join(names[tag] for tag in body.tag_ids[:3])


def _check_target(body: CheckBody, steam: SteamClient, names: Mapping[int, str]) -> Target:
    """Works out what a check compares: a Steam game, or an idea from its tags and price.

    Args:
        body: The request.
        steam: The Steam client.
        names: Tag ID to name.

    Returns:
        The target.

    Raises:
        HTTPException: 422 if the request asks for both or neither, has unknown tags, or the
            game can't be compared.
    """
    if (body.app_id is None) == (not body.tag_ids):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Pick a Steam game or some tags, not both."
        )
    try:
        if body.app_id is not None:
            return comparables.game_target(steam, body.app_id, datetime.now(UTC).date())
        if any(tag not in names for tag in body.tag_ids):
            raise ValueError("Some of those tags aren't Steam tags.")
        return comparables.concept_target(
            _concept_name(body, names), body.tag_ids, body.price_cents
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@app.post("/api/checks", status_code=status.HTTP_201_CREATED)
def start_check(
    body: CheckBody, conn: Conn, steam: Steam, background: BackgroundTasks
) -> dict[str, int]:
    """Starts a check: saves it as running and runs it in the background.

    Args:
        body: A Steam game's app ID, or an idea's tags (2 to 10) and price.
        conn: Database connection.
        steam: The Steam client.
        background: Where to queue the check, which runs after the answer is sent.

    Returns:
        {"check_id": ...} for the new check.

    Raises:
        HTTPException: 422 if the request can't be checked.
    """
    names = tag_names(steam)
    target = _check_target(body, steam, names)
    check_id = checks.create_check(
        conn,
        kind="steam_game" if target.app_id is not None else "concept",
        name=target.name,
        app_id=target.app_id,
        inputs=body.model_dump(exclude_none=True),
    )
    check_runner.mark_waiting(check_id)
    background.add_task(
        check_runner.run,
        check_id,
        target,
        steam,
        names,
        same_price_band=body.same_price_band,
        http=get_http(),
    )
    return {"check_id": check_id}


@app.get("/api/checks")
def list_checks(conn: Conn, steam: Steam) -> list[dict[str, object]]:
    """Gets past checks, newest first, and starts today's jobs if it's a new day.

    Args:
        conn: Database connection.
        steam: The Steam client.

    Returns:
        One row per check, with the headline numbers once it's done.
    """
    daily_jobs.start_if_needed(steam, get_http())
    return checks.list_checks(conn)


@app.get("/api/checks/{check_id}")
def get_check(check_id: int, conn: Conn) -> dict[str, object]:
    """Gets a check's status, current step, and result.

    Args:
        check_id: The check's ID.
        conn: Database connection.

    Returns:
        The check, plus "progress": the current step while it runs, or None.

    Raises:
        HTTPException: 404 if there's no such check.
    """
    # Read the step before the row. The runner saves the row before clearing the step, so a
    # check that's still "running" with no step really did stop (the app was restarted).
    progress = check_runner.status(check_id)
    check = checks.get_check(conn, check_id)
    if check is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No check with that ID.")
    if check["status"] == checks.RUNNING and progress is None:
        check["status"] = checks.FAILED
        check["error"] = "It stopped before finishing, probably because the app was restarted."
    check["progress"] = progress
    # The newest followers and wishlist rank, which keep changing after the check ran.
    app_id = check.get("app_id")
    check["attention"] = interest.latest(conn, int(app_id)) if app_id else None
    check["estimates"] = interest.estimates(conn, int(app_id), check["attention"]) if app_id else []
    return check


@app.get("/api/checks/{check_id}/actuals")
def check_actuals(check_id: int, conn: Conn, steam: Steam) -> dict[str, object]:
    """Gets a checked Steam game's real review totals, to score the check's forecast against.

    Args:
        check_id: The check's ID.
        conn: Database connection.
        steam: The Steam client.

    Returns:
        {"launch_date", "actuals"} from comparables.actuals(). Ideas have no actuals.

    Raises:
        HTTPException: 404 if there's no such check.
    """
    check = checks.get_check(conn, check_id)
    if check is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No check with that ID.")
    if check["app_id"] is None:
        return {"launch_date": None, "actuals": []}
    return comparables.actuals(steam, int(check["app_id"]), datetime.now(UTC).date())


@app.delete("/api/checks/{check_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_check(check_id: int, conn: Conn) -> None:
    """Deletes a check.

    Args:
        check_id: The check's ID.
        conn: Database connection.

    Raises:
        HTTPException: 404 if there's no such check.
    """
    if not checks.delete_check(conn, check_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No check with that ID.")
