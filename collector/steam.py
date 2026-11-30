"""Gets game data from the Steam store and Steam's Web API.

This covers searching games by name, store page details, user tags, ratings, current player
counts, finding games by tag, and reviews over time (the store's review graph). None of these
need an API key, so we don't send one.

Typical usage example:

  steam = SteamClient(HttpClient())
  hits = steam.search_games("slay the spire")
  items = steam.get_store_items([hit.app_id for hit in hits])
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from collector.http_client import HttpClient, HttpError

logger = logging.getLogger(__name__)

STORE_URL = "https://store.steampowered.com"
API_URL = "https://api.steampowered.com"
COUNTRY = "US"
LANGUAGE = "english"
STORE_ITEMS_BATCH = 50  # How many app IDs we ask GetItems about at once.
PRICE_BATCH = 100  # How many app IDs we ask the store for prices about at once.
TAGS_PER_GAME = 20  # Steam gives back at most 20 tags per game.
LIST_PAGE_SIZE = 50  # Games per page when reading a whole store list.
TAG_SEARCH_GAMES_ONLY = "998"  # Store search category for full games, so no DLC or soundtracks.
GAME_ITEM_TYPE = 0  # GetItems type for full games. Soundtracks are 11, DLC is 4, mods are 2.

_RELEASE_DATE_FORMATS = ("%b %d, %Y", "%d %b, %Y", "%B %d, %Y", "%d %B, %Y")
# Only matches single app IDs. Bundles list several, like data-ds-appid="1,2,3".
_SEARCH_APPID = re.compile(r'data-ds-appid="(\d+)"')


@dataclass(frozen=True)
class Price:
    """A price from the Steam store.

    Attributes:
        initial_cents: Normal price before any sale, in cents.
        final_cents: What it actually costs right now, in cents.
        discount_pct: How much it's discounted, from 0 to 100.
        currency: Currency code, like ``"USD"``.
    """

    initial_cents: int
    final_cents: int
    discount_pct: int
    currency: str


@dataclass(frozen=True)
class SearchHit:
    """One result from searching the store by name.

    Attributes:
        app_id: Steam app ID.
        name: Name on the store.
        image_url: Small picture of the game for showing in a list, if Steam has one.
        price: Current price, or None if it's free or has no price.
    """

    app_id: int
    name: str
    image_url: str | None
    price: Price | None


@dataclass(frozen=True)
class AppDetails:
    """Store page details for one app, from the store's ``appdetails`` API.

    Attributes:
        app_id: Steam app ID.
        name: Name on the store.
        app_type: What kind of app it is, like ``"game"``, ``"dlc"`` or ``"demo"``.
        is_free: True if it's free to play.
        release_date: When it came out, or None if it's not out yet or has no exact date.
        coming_soon: True if the store page says it isn't out yet.
        developers: Names of the developers.
        publishers: Names of the publishers.
        genres: Steam store genres, like ``("Indie", "Strategy")``.
        price: Current price, or None if it's free or has no price.
        short_description: The short blurb from the store page.
        header_image: Link to the store page's header picture, if there is one.
    """

    app_id: int
    name: str
    app_type: str
    is_free: bool
    release_date: date | None
    coming_soon: bool
    developers: tuple[str, ...]
    publishers: tuple[str, ...]
    genres: tuple[str, ...]
    price: Price | None
    short_description: str
    header_image: str | None


@dataclass(frozen=True)
class ReviewSummary:
    """A game's overall review score, like the one on its store page.

    Attributes:
        review_count: How many reviews the score is based on.
        pct_positive: Percent of those reviews that are positive, from 0 to 100.
        score_label: Steam's label for the score, like ``"Very Positive"``.
    """

    review_count: int
    pct_positive: int
    score_label: str


@dataclass(frozen=True)
class StoreItem:
    """Tags and rating for one app, from ``IStoreBrowseService/GetItems``.

    Attributes:
        app_id: Steam app ID.
        name: Name on the store.
        tag_weights: Tag ID mapped to its weight (how strongly players voted for it). The
            strongest tag comes first.
        reviews: Review score, or None if the game doesn't have reviews yet.
        release_date: When it came out on Steam, or None if it's not out yet. For a game that
            started in Early Access, this is the full release.
        item_type: Steam's number for what kind of app it is. See GAME_ITEM_TYPE.
        early_access_date: When an Early Access game first went on sale, or None if it never
            was in Early Access.
    """

    app_id: int
    name: str
    tag_weights: dict[int, int] = field(default_factory=dict)
    reviews: ReviewSummary | None = None
    release_date: date | None = None
    item_type: int | None = None
    early_access_date: date | None = None

    @property
    def is_game(self) -> bool:
        """Whether this is a full game, not a soundtrack, DLC, or mod."""
        return self.item_type == GAME_ITEM_TYPE

    @property
    def launch_date(self) -> date | None:
        """The first day people could buy and review it (Early Access counts), or None."""
        return self.early_access_date or self.release_date


@dataclass(frozen=True)
class ReviewRollup:
    """Review counts for one stretch of time (a week or a month) from the review histogram.

    Attributes:
        start: First day of the stretch (UTC).
        up: Positive reviews posted in it.
        down: Negative reviews posted in it.
    """

    start: date
    up: int
    down: int


@dataclass(frozen=True)
class ReviewHistogram:
    """How many reviews a game got over time, from the store's review graph.

    Steam splits the time into calendar months for most games, but uses weeks for some (often
    ones with few reviews). Stretches with no reviews are left out.

    Attributes:
        start_date: The day reviews start (the launch, Early Access included), or None.
        rollup_type: "month" or "week".
        rollups: The stretches, oldest first.
    """

    start_date: date | None
    rollup_type: str
    rollups: tuple[ReviewRollup, ...]


@dataclass(frozen=True)
class TagSearchPage:
    """One page of store search results for games that have all the given tags.

    Attributes:
        app_ids: App IDs on this page, in the store's order, with no repeats.
        total_count: How many games match in total, across all pages.
    """

    app_ids: list[int]
    total_count: int


def parse_release_date(text: str) -> date | None:
    """Turns a store release date like ``Jan 23, 2019`` into a date.

    Args:
        text: The date text from the store.

    Returns:
        The date, or None if the text isn't an exact date (like "Coming soon" or "Q1 2027").
    """
    for fmt in _RELEASE_DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _batches(items: list[int], size: int) -> Iterator[list[int]]:
    """Splits a list into smaller chunks.

    Args:
        items: The list to split up.
        size: The most items a chunk can have.

    Yields:
        Chunks of up to ``size`` items, in order.
    """
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _price_from_overview(overview: dict[str, Any] | None) -> Price | None:
    """Makes a Price from the ``price_overview`` part of an ``appdetails`` response.

    Args:
        overview: The raw price data, or None if the game is free or has no price.

    Returns:
        The price, or None if there isn't one.
    """
    if not overview:
        return None
    return Price(
        initial_cents=int(overview["initial"]),
        final_cents=int(overview["final"]),
        discount_pct=int(overview.get("discount_percent", 0)),
        currency=str(overview["currency"]),
    )


def _price_from_search(price: dict[str, Any] | None) -> Price | None:
    """Makes a Price from a search result. Search results don't include the discount.

    Args:
        price: The raw price data, or None if the game is free or has no price.

    Returns:
        The price, with the discount worked out from the normal and current prices, or None.
    """
    if not price:
        return None
    initial, final = int(price["initial"]), int(price["final"])
    discount = round(100 * (initial - final) / initial) if initial else 0
    return Price(initial, final, discount, str(price["currency"]))


def _names(entries: Iterable[Any] | None, key: str | None = None) -> tuple[str, ...]:
    """Pulls the names out of a list from the JSON.

    Args:
        entries: A list of names, or a list of objects if ``key`` is given. None counts as an
            empty list.
        key: Which field has the name in each object.

    Returns:
        The names, in order.
    """
    return tuple(str(e[key] if key else e) for e in entries or [])


def _review_summary(reviews: dict[str, Any] | None) -> ReviewSummary | None:
    """Makes a ReviewSummary from the ``reviews`` part of a GetItems response.

    Args:
        reviews: The raw review data, or None.

    Returns:
        The summary, or None if the game has no reviews.
    """
    if not reviews:
        return None
    # The filtered score is the one the store page shows. It leaves out off-topic review bombs.
    summary = reviews.get("summary_filtered") or reviews.get("summary_unfiltered")
    if not summary or not summary.get("review_count"):
        return None
    return ReviewSummary(
        review_count=int(summary["review_count"]),
        pct_positive=int(summary["percent_positive"]),
        score_label=str(summary.get("review_score_label", "")),
    )


def _store_item(raw: dict[str, Any]) -> StoreItem:
    """Makes a StoreItem from one entry in a GetItems response.

    Args:
        raw: The raw entry.

    Returns:
        The item, with its tags sorted strongest first.
    """
    tags = sorted(raw.get("tags") or [], key=lambda t: -int(t.get("weight", 0)))
    release = raw.get("release") or {}
    return StoreItem(
        app_id=int(raw["appid"]),
        name=str(raw.get("name", "")),
        tag_weights={int(t["tagid"]): int(t.get("weight", 0)) for t in tags},
        reviews=_review_summary(raw.get("reviews")),
        release_date=_utc_date(release.get("steam_release_date")),
        item_type=int(raw["type"]) if "type" in raw else None,
        early_access_date=_utc_date(release.get("original_steam_release_date")),
    )


def _utc_date(timestamp: int | str | None) -> date | None:
    """Turns a Unix timestamp from Steam (sometimes sent as text) into a UTC date.

    Args:
        timestamp: Seconds since 1970, or None.

    Returns:
        The date, or None if there's no timestamp.
    """
    return datetime.fromtimestamp(int(timestamp), UTC).date() if timestamp else None


def _review_histogram(results: dict[str, Any]) -> ReviewHistogram:
    """Makes a ReviewHistogram from the ``results`` part of an ``appreviewhistogram`` response.

    Args:
        results: The raw results. Games with no reviews have no ``rollups`` at all.

    Returns:
        The histogram.
    """
    rollups = tuple(
        ReviewRollup(
            start=_utc_date(r["date"]) or date.min,
            up=int(r.get("recommendations_up", 0)),
            down=int(r.get("recommendations_down", 0)),
        )
        for r in results.get("rollups") or []
    )
    return ReviewHistogram(
        start_date=_utc_date(results.get("start_date")),
        rollup_type=str(results.get("rollup_type", "month")),
        rollups=tuple(sorted(rollups, key=lambda r: r.start)),
    )


class SteamClient:
    """Gets data from the Steam store and Web API. It only reads, never changes anything."""

    def __init__(self, http: HttpClient) -> None:
        """Sets up the client.

        Args:
            http: The shared HttpClient, which handles rate limits and retries.
        """
        self._http = http

    def search_games(self, term: str, limit: int = 10) -> list[SearchHit]:
        """Searches the store by game name, like the store's search box.

        Args:
            term: What to search for, like ``"slay the spire"``.
            limit: The most results to return.

        Returns:
            Matching apps, best match first. Bundles and packages are left out.

        Raises:
            HttpError: If the request failed.
        """
        data = self._http.get_json(
            f"{STORE_URL}/api/storesearch/", {"term": term, "l": LANGUAGE, "cc": COUNTRY}
        )
        hits = [
            SearchHit(
                app_id=int(item["id"]),
                name=str(item["name"]),
                image_url=item.get("tiny_image"),
                price=_price_from_search(item.get("price")),
            )
            for item in data.get("items", [])
            if item.get("type") == "app"
        ]
        return hits[:limit]

    def get_prices(self, app_ids: Iterable[int]) -> dict[int, Price | None]:
        """Gets current prices for a bunch of apps, many per request.

        Args:
            app_ids: Steam app IDs. If one shows up twice, it's only fetched once.

        Returns:
            A dict of app ID to Price. Free games (and games with no price) map to None. Apps
            the store doesn't know are left out.

        Raises:
            HttpError: If a request failed.
        """
        prices: dict[int, Price | None] = {}
        for batch in _batches(list(dict.fromkeys(app_ids)), PRICE_BATCH):
            data = self._http.get_json(
                f"{STORE_URL}/api/appdetails",
                {"appids": ",".join(map(str, batch)), "cc": COUNTRY, "filters": "price_overview"},
            )
            for app_id in batch:
                entry = (data or {}).get(str(app_id)) or {}
                if entry.get("success"):
                    # Free games come back with an empty list instead of a price.
                    raw = entry.get("data") if isinstance(entry.get("data"), dict) else {}
                    prices[app_id] = _price_from_overview(raw.get("price_overview"))
        return prices

    def get_app_details(self, app_id: int) -> AppDetails | None:
        """Gets the store page details for one app, like its type, genres, release date and price.

        Args:
            app_id: Steam app ID.

        Returns:
            The details, or None if the store doesn't have a page for this app.

        Raises:
            HttpError: If the request failed.
        """
        data = self._http.get_json(
            f"{STORE_URL}/api/appdetails", {"appids": app_id, "cc": COUNTRY, "l": LANGUAGE}
        )
        entry = (data or {}).get(str(app_id)) or {}
        if not entry.get("success"):
            logger.info("No store details for app %d", app_id)
            return None
        raw = entry["data"]
        release = raw.get("release_date") or {}
        return AppDetails(
            app_id=app_id,
            name=str(raw.get("name", "")),
            app_type=str(raw.get("type", "")),
            is_free=bool(raw.get("is_free", False)),
            release_date=parse_release_date(release.get("date", "")),
            coming_soon=bool(release.get("coming_soon", False)),
            developers=_names(raw.get("developers")),
            publishers=_names(raw.get("publishers")),
            genres=_names(raw.get("genres"), "description"),
            price=_price_from_overview(raw.get("price_overview")),
            short_description=str(raw.get("short_description", "")),
            header_image=raw.get("header_image"),
        )

    def get_store_items(self, app_ids: Iterable[int]) -> dict[int, StoreItem]:
        """Gets user tags (with weights) and review scores for a bunch of apps at once.

        Args:
            app_ids: Steam app IDs. If one shows up twice, it's only fetched once.

        Returns:
            A dict of app ID to StoreItem, for every app Steam knows about.

        Raises:
            HttpError: If a request failed.
        """
        items: dict[int, StoreItem] = {}
        for batch in _batches(list(dict.fromkeys(app_ids)), STORE_ITEMS_BATCH):
            request = {
                "ids": [{"appid": app_id} for app_id in batch],
                "context": {"language": LANGUAGE, "country_code": COUNTRY},
                "data_request": {
                    "include_tag_count": TAGS_PER_GAME,
                    "include_reviews": True,
                    "include_release": True,
                },
            }
            data = self._http.get_json(
                f"{API_URL}/IStoreBrowseService/GetItems/v1/",
                {"input_json": json.dumps(request)},
            )
            for raw in (data.get("response") or {}).get("store_items", []):
                if raw.get("success") == 1 and "appid" in raw:
                    item = _store_item(raw)
                    items[item.app_id] = item
        return items

    def get_current_players(self, app_id: int) -> int | None:
        """Gets how many people are playing a game right now.

        Args:
            app_id: Steam app ID.

        Returns:
            The number of players, or None if Steam doesn't have a count for this app.

        Raises:
            HttpError: If the request failed for some reason other than "no data".
        """
        try:
            data = self._http.get_json(
                f"{API_URL}/ISteamUserStats/GetNumberOfCurrentPlayers/v1/", {"appid": app_id}
            )
        except HttpError as exc:
            if exc.status == 404:  # Steam sends a 404 for apps that don't track players.
                return None
            raise
        response = data.get("response") or {}
        return int(response["player_count"]) if response.get("result") == 1 else None

    def get_tag_names(self) -> dict[int, str]:
        """Gets the names of all the Steam user tags.

        Returns:
            A dict of tag ID to its English name.

        Raises:
            HttpError: If the request failed.
        """
        data = self._http.get_json(
            f"{API_URL}/IStoreService/GetTagList/v1/", {"language": LANGUAGE}
        )
        return {
            int(t["tagid"]): str(t["name"]) for t in (data.get("response") or {}).get("tags", [])
        }

    def search_by_tags(self, tag_ids: Iterable[int], start: int = 0) -> TagSearchPage:
        """Finds games that have all of the given tags, in the store's usual order.

        Args:
            tag_ids: Steam tag IDs. A game needs every one of them to show up.
            start: Which result to start from, for getting later pages.

        Returns:
            One page of results. Steam gives about 25 games per page.

        Raises:
            HttpError: If the request failed.
        """
        return self._search(
            {
                "start": start,
                "tags": ",".join(str(t) for t in tag_ids),
                "category1": TAG_SEARCH_GAMES_ONLY,
            }
        )

    def list_by_release(self, start: int = 0) -> TagSearchPage:
        """Lists every full game on the store, newest release first.

        Args:
            start: Which result to start from. Pages hold LIST_PAGE_SIZE games.

        Returns:
            One page of results.

        Raises:
            HttpError: If the request failed.
        """
        return self._search(
            {"start": start, "sort_by": "Released_DESC", "category1": TAG_SEARCH_GAMES_ONLY}
        )

    def most_wishlisted(self, start: int = 0) -> TagSearchPage:
        """Lists upcoming games by how many wishlists they have, most first.

        Steam doesn't publish the wishlist counts, only this order.

        Args:
            start: Which result to start from. Pages hold LIST_PAGE_SIZE games.

        Returns:
            One page of results.

        Raises:
            HttpError: If the request failed.
        """
        return self._search({"start": start, "filter": "popularwishlist"})

    def _search(self, params: dict[str, str | int]) -> TagSearchPage:
        """Runs one store search and reads the app IDs out of the results.

        Args:
            params: The search's own parameters, like ``start`` and ``tags``.

        Returns:
            One page of results.

        Raises:
            HttpError: If the request failed.
        """
        data = self._http.get_json(
            f"{STORE_URL}/search/results/",
            {
                "query": "",
                "count": LIST_PAGE_SIZE,
                "json": 1,
                "infinite": 1,
                "cc": COUNTRY,
                "l": LANGUAGE,
                **params,
            },
        )
        app_ids = [int(a) for a in _SEARCH_APPID.findall(data.get("results_html", ""))]
        return TagSearchPage(list(dict.fromkeys(app_ids)), int(data.get("total_count", 0)))

    def get_review_histogram(self, app_id: int) -> ReviewHistogram | None:
        """Gets how many reviews a game got per week or month, from the store's review graph.

        The counts cover every language, like the store's total review count.

        Args:
            app_id: Steam app ID.

        Returns:
            The histogram, or None if the store has no review graph for this app.

        Raises:
            HttpError: If the request failed.
        """
        data = self._http.get_json(f"{STORE_URL}/appreviewhistogram/{app_id}", {"l": LANGUAGE})
        results = (data or {}).get("results")
        if not data or data.get("success") != 1 or not isinstance(results, dict):
            return None
        return _review_histogram(results)
