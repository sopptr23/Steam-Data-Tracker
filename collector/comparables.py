"""Compares a game, or an idea for one, with similar games that came out 1 to 6 years ago.

How a check works:

1. Make a tag profile for the game: its own Steam tags, or the tags typed in for an idea.
2. Search the store with the profile's strongest tags, the same way groups do (similarity.py).
   The store lists popular games first, so instead of reading only the first pages, it reads
   pages spread over the whole list. Reading only the top would leave out the games that sold
   poorly and make every idea look like a hit.
3. Keep full games that launched 1 to 6 years ago, score them by how close their tags are, and
   keep the 50 closest (optionally only ones in the same price band).
4. Get each one's first-year reviews (outcomes.py) and sum them up. For a game that's already
   out, also compare its reviews so far with where the similar games were at the same age.

Typical usage example:

  target = concept_target(name="Co-op horror", tag_ids=(1667, 3843), price_cents=999)
  result = compare(conn, steam, target, tag_names, on_progress=logger.info)
  print(result["summary"]["median"])
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta

import psycopg

from collector import catalog, community, interest, outcomes, similarity
from collector.http_client import HttpClient, HttpError
from collector.outcomes import Outcome
from collector.steam import Price, SteamClient, StoreItem

logger = logging.getLogger(__name__)

MAX_AGE_DAYS = catalog.MAX_AGE_DAYS  # Older games sold into a different market.
MIN_AGE_DAYS = outcomes.FULL_YEAR_DAYS  # Younger games don't have a full first year yet.
MAX_COMPARABLES = 50
MIN_PACE_DAYS = 7  # Before this, every game is near 0 reviews, so comparing says nothing.
# GetItems gives the planned launch day, but a game unlocks at a set hour (and launches slip),
# so for a date this recent the store page is asked whether it's really out.
RECHECK_LAUNCH_DAYS = 7
# In its first month, a game's own reviews are too few to grow from, so its followers and
# wishlist rank still set the forecast.
FOLLOWERS_UNTIL_DAYS = 30
MIN_SIMILARITY_PCT = 50.0  # Games matching less than this share too few tags to compare with.
PRICE_LOOKUP_LIMIT = 150  # Prices are only looked up for this many of the closest games.
MIN_CONCEPT_TAGS = 2
MAX_CONCEPT_TAGS = 10
CONCEPT_TAG_STEP = 0.1  # An idea's tags get weights 1.0, 0.9, 0.8 ... in the order picked.
TAGS_SHOWN = 8
PAGES_PER_SEARCH = 4  # Result pages read per search, spread over the whole result list.
PRICE_BANDS = (
    (0, "free"),
    (999, "under_10"),
    (1999, "10_to_20"),
)  # (Highest price in cents, band). Anything above the last one is "20_up".

ProgressFn = Callable[[str], None]


@dataclass(frozen=True)
class Target:
    """The game (or idea) being checked.

    Attributes:
        name: What to call it.
        app_id: Its Steam app ID, or None for an idea.
        profile: Tag ID to strength (0 to 1), strongest first.
        price_cents: Its normal price in US cents, or None if it's free or unknown.
        launch_date: When it came out (Early Access counts), or None if it isn't out yet.
    """

    name: str
    app_id: int | None
    profile: dict[int, float]
    price_cents: int | None
    launch_date: date | None


@dataclass(frozen=True)
class Comparable:
    """A similar past game, with how it did.

    Attributes:
        app_id: Steam app ID.
        name: Name on the store.
        similarity_pct: How close its tags are to the target's, from 0 to 100.
        launch_date: When it came out (Early Access counts).
        price_cents: Its normal price in US cents, or None if it's free or unknown.
        rating_pct: Percent of its reviews that are positive, or None.
        review_count: All its reviews to date, or None.
    """

    app_id: int
    name: str
    similarity_pct: float
    launch_date: date | None
    price_cents: int | None
    rating_pct: int | None
    review_count: int | None


def price_band(cents: int | None) -> str:
    """Puts a price into a band, so games can be compared with others at a similar price.

    Args:
        cents: The normal price in US cents, or None for free.

    Returns:
        "free", "under_10", "10_to_20" or "20_up".
    """
    for highest, band in PRICE_BANDS:
        if (cents or 0) <= highest:
            return band
    return "20_up"


def concept_target(name: str, tag_ids: Iterable[int], price_cents: int | None) -> Target:
    """Makes a target for a game idea from the tags picked for it.

    Args:
        name: What to call the idea.
        tag_ids: 2 to 10 tag IDs, most important first.
        price_cents: The planned price in US cents, or None (or 0) for free.

    Returns:
        The target.

    Raises:
        ValueError: If there are too few or too many tags, or a tag is picked twice.
    """
    tags = list(tag_ids)
    if len(set(tags)) != len(tags):
        raise ValueError("Each tag can only be picked once.")
    if not MIN_CONCEPT_TAGS <= len(tags) <= MAX_CONCEPT_TAGS:
        raise ValueError(f"Pick between {MIN_CONCEPT_TAGS} and {MAX_CONCEPT_TAGS} tags.")
    profile = {tag: round(1 - i * CONCEPT_TAG_STEP, 2) for i, tag in enumerate(tags)}
    return Target(name, None, profile, price_cents or None, None)


def game_target(steam: SteamClient, app_id: int, today: date) -> Target:
    """Makes a target for a game on Steam, released or not.

    Args:
        steam: The Steam client.
        app_id: Steam app ID.
        today: Today's date. A launch date after it counts as not out yet.

    Returns:
        The target.

    Raises:
        ValueError: If Steam has no tags for the game, or it isn't a full game.
        HttpError: If a request failed.
    """
    item = steam.get_store_items([app_id]).get(app_id)
    if item is None or not item.tag_weights:
        raise ValueError("Steam has no tag data for that game, so it can't be compared.")
    if item.item_type is not None and not item.is_game:
        raise ValueError("That isn't a full game (it looks like DLC, a soundtrack or a mod).")
    price = steam.get_prices([app_id]).get(app_id)
    launched = item.launch_date if item.launch_date and item.launch_date <= today else None
    if launched and (today - launched).days <= RECHECK_LAUNCH_DAYS and _coming_soon(steam, app_id):
        launched = None
    return Target(
        name=item.name,
        app_id=app_id,
        profile=similarity.normalize(item.tag_weights),
        price_cents=price.initial_cents if price else None,
        launch_date=launched,
    )


def _coming_soon(steam: SteamClient, app_id: int) -> bool:
    """Checks whether the store page still says a game is coming soon.

    Args:
        steam: The Steam client.
        app_id: Steam app ID.

    Returns:
        True if the store page says it isn't out yet. False if it's out or has no page.

    Raises:
        HttpError: If the request failed.
    """
    details = steam.get_app_details(app_id)
    return details is not None and details.coming_soon


def sample_offsets(
    total: int, pages: int, page_size: int = similarity.SEARCH_PAGE_SIZE
) -> list[int]:
    """Picks which result pages to read so they're spread over the whole list.

    Each page sits in the middle of an equal slice of the list, so the most popular games
    (always at the top) don't get more than their share.

    Args:
        total: How many results the search has.
        pages: How many pages to read.
        page_size: Results per page.

    Returns:
        Start positions. If the whole list fits in ``pages`` pages, that's every page from 0.
    """
    if total <= pages * page_size:
        return [p * page_size for p in range(max(math.ceil(total / page_size), 1))]
    step = total / pages
    return [int((i + 0.5) * step) for i in range(pages)]


def sample_candidates(steam: SteamClient, queries: list[tuple[tuple[int, ...], int]]) -> list[int]:
    """Runs the store searches, reading pages spread over each one's results.

    Args:
        steam: The Steam client.
        queries: (tag IDs, pages to read) pairs from similarity.search_queries().

    Returns:
        App IDs with no repeats, in the order they were found.

    Raises:
        HttpError: If a search failed.
    """
    found: dict[int, None] = {}
    for tag_ids, pages in queries:
        first = steam.search_by_tags(tag_ids, start=0)
        offsets = sample_offsets(first.total_count, pages)
        if offsets[0] == 0:  # The whole list fits, so the first page is part of the sample.
            found.update(dict.fromkeys(first.app_ids))
            offsets = offsets[1:]
        for start in offsets:
            found.update(dict.fromkeys(steam.search_by_tags(tag_ids, start=start).app_ids))
    return list(found)


def choose_search_tags(
    profile: Mapping[int, float], generic_tag_ids: AbstractSet[int]
) -> tuple[int, ...]:
    """Picks the tags to search the store with: the strongest specific ones first.

    If there are fewer than 3 specific tags, generic ones (like "Online Co-Op") fill the gap.
    They only get searched paired with a specific tag (see search_queries()), so an idea like
    "co-op horror" finds co-op horror games, not every co-op game.

    Args:
        profile: The target's tag profile, strongest first.
        generic_tag_ids: Tags like "Singleplayer" that most games have.

    Returns:
        Up to similarity.SEARCH_TAG_COUNT tag IDs, specific ones first.
    """
    specific = similarity.choose_search_tags(profile, generic_tag_ids)
    room = similarity.SEARCH_TAG_COUNT - len(specific)
    fill = tuple(tag for tag in profile if tag in generic_tag_ids)[: max(room, 0)]
    return specific + fill if specific else specific


def search_queries(
    search_tags: tuple[int, ...], generic_tag_ids: AbstractSet[int]
) -> list[tuple[tuple[int, ...], int]]:
    """Plans the store searches: each specific tag alone, and every pair of search tags.

    Pairs get as many pages as single tags. Games found by a pair share two of the target's
    main tags, so they tend to be the closest matches.

    Args:
        search_tags: Tags from choose_search_tags().
        generic_tag_ids: Tags that are never searched alone.

    Returns:
        (tag IDs, pages to read) pairs, like similarity.search_queries() makes.
    """
    return [
        (tags, PAGES_PER_SEARCH)
        for tags, _ in similarity.search_queries(search_tags, ())
        if len(tags) > 1 or tags[0] not in generic_tag_ids
    ]


def in_window(launch: date | None, today: date) -> bool:
    """Checks whether a game launched 1 to 6 years ago.

    Args:
        launch: The launch date, or None.
        today: Today's date.

    Returns:
        True if it's in that range.
    """
    if launch is None:
        return False
    return today - timedelta(days=MAX_AGE_DAYS) <= launch <= today - timedelta(days=MIN_AGE_DAYS)


def score_candidates(
    profile: Mapping[int, float],
    items: Iterable[StoreItem],
    generic_tag_ids: AbstractSet[int],
    today: date,
) -> list[tuple[StoreItem, float]]:
    """Scores the full games that launched 1 to 6 years ago by how close their tags are.

    Games with few or no reviews are kept on purpose: they're the ones that didn't sell.

    Args:
        profile: The target's tag profile.
        items: The candidates.
        generic_tag_ids: Tags that count for less, like "Singleplayer".
        today: Today's date.

    Returns:
        (game, similarity from 0 to 100) pairs, closest first. Ties go to the lower app ID so
        the order is always the same.
    """
    scored = [
        (item, similarity.similarity_pct(profile, item.tag_weights, generic_tag_ids))
        for item in items
        if item.is_game and item.tag_weights and in_window(item.launch_date, today)
    ]
    scored.sort(key=lambda pair: (-pair[1], pair[0].app_id))
    return scored


def pick_comparables(
    steam: SteamClient,
    scored: list[tuple[StoreItem, float]],
    band: str | None,
    limit: int = MAX_COMPARABLES,
) -> list[Comparable]:
    """Looks up prices for the closest games and keeps the best ``limit``.

    Games below MIN_SIMILARITY_PCT are left out, even if that leaves fewer than ``limit``. A
    short list of close games says more than a long list padded with loose ones.

    Args:
        steam: The Steam client.
        scored: Games and their similarity, closest first.
        band: Only keep games in this price band, or None to keep any price.
        limit: The most games to keep.

    Returns:
        The comparable games, closest first.

    Raises:
        HttpError: If the price lookup failed.
    """
    top = [pair for pair in scored if pair[1] >= MIN_SIMILARITY_PCT][:PRICE_LOOKUP_LIMIT]
    prices = steam.get_prices(item.app_id for item, _ in top)
    picked: list[Comparable] = []
    for item, similarity_pct in top:
        if band is not None and (
            item.app_id not in prices or price_band(_cents(prices, item)) != band
        ):
            continue
        picked.append(_comparable(item, similarity_pct, _cents(prices, item)))
        if len(picked) == limit:
            break
    return picked


def _cents(prices: Mapping[int, Price | None], item: StoreItem) -> int | None:
    """Gets a game's normal price from a price lookup.

    Args:
        prices: App ID to Price (or None for free) from SteamClient.get_prices().
        item: The game.

    Returns:
        The price in cents, or None if it's free or unknown.
    """
    price = prices.get(item.app_id)
    return price.initial_cents if price else None


def _comparable(item: StoreItem, similarity_pct: float, price_cents: int | None) -> Comparable:
    """Makes a Comparable from a store item.

    Args:
        item: The game.
        similarity_pct: How close its tags are to the target's.
        price_cents: Its normal price, or None.

    Returns:
        The comparable.
    """
    return Comparable(
        app_id=item.app_id,
        name=item.name,
        similarity_pct=similarity_pct,
        launch_date=item.launch_date,
        price_cents=price_cents,
        rating_pct=item.reviews.pct_positive if item.reviews else None,
        review_count=item.reviews.review_count if item.reviews else None,
    )


def fetch_outcomes(
    conn: psycopg.Connection,
    steam: SteamClient,
    app_ids: list[int],
    today: date,
    on_progress: ProgressFn,
) -> dict[int, Outcome]:
    """Gets first-year reviews for games, from the database when saved, otherwise from Steam.

    New ones get saved once the game is a full year old. A game whose review graph can't be
    read is left out instead of stopping the check.

    Args:
        conn: Database connection.
        steam: The Steam client.
        app_ids: Steam app IDs.
        today: Today's date.
        on_progress: Called with a short status line as it goes.

    Returns:
        App ID to outcome, for the games it could get.
    """
    found = outcomes.load_outcomes(conn, app_ids)
    missing = [app_id for app_id in app_ids if app_id not in found]
    for count, app_id in enumerate(missing, start=1):
        on_progress(f"Getting first-year reviews for {count} of {len(missing)} games")
        try:
            outcome = outcomes.outcome_from_histogram(steam.get_review_histogram(app_id))
        except HttpError as exc:
            logger.warning("Skipped app %d: couldn't get its review graph: %s", app_id, exc)
            continue
        if outcome is not None and outcome.is_full_year(today):
            outcomes.save_outcome(conn, app_id, outcome)
            found[app_id] = outcome
    return found


def _target_outcome(steam: SteamClient, target: Target) -> Outcome | None:
    """Gets the reviews so far for a target that's already out.

    Args:
        steam: The Steam client.
        target: The game being checked.

    Returns:
        Its reviews by month, or None if it isn't out or has no review graph.

    Raises:
        HttpError: If the request failed.
    """
    if target.app_id is None or target.launch_date is None:
        return None
    return outcomes.outcome_from_histogram(steam.get_review_histogram(target.app_id))


def generic_tag_ids(tag_names: Mapping[int, str]) -> set[int]:
    """Finds the IDs of the generic tags, like "Singleplayer".

    Args:
        tag_names: Tag ID to name.

    Returns:
        The generic tags' IDs.
    """
    return {tag for tag, name in tag_names.items() if name in similarity.GENERIC_TAG_NAMES}


def compare(
    conn: psycopg.Connection,
    steam: SteamClient,
    target: Target,
    tag_names: Mapping[int, str],
    *,
    same_price_band: bool = False,
    today: date | None = None,
    on_progress: ProgressFn = lambda _: None,
    http: HttpClient | None = None,
) -> dict[str, object]:
    """Runs a whole check: finds similar past games and sums up how they did.

    Once the catalog is built, similar games come from all of it. Before that, they come from
    store search pages, which makes about 70 store requests (a minute or two).

    Args:
        conn: Database connection, for the catalog, saved outcomes, and followers.
        steam: The Steam client.
        target: The game or idea being checked.
        tag_names: Tag ID to name.
        same_price_band: Only compare with games in the target's price band.
        today: Today's date (UTC if not given).
        on_progress: Called with a short status line as it goes.
        http: The shared HttpClient, for reading a Steam game's followers. Skipped if None.

    Returns:
        The result as plain JSON-ready data. See build_result().

    Raises:
        HttpError: If a search or lookup failed.
    """
    today = today or datetime.now(UTC).date()
    generic = generic_tag_ids(tag_names)
    on_progress("Finding similar games")
    search_tags = choose_search_tags(target.profile, generic)
    items, source = _candidate_items(conn, steam, target, search_tags, generic, today)
    scored = score_candidates(target.profile, items, generic, today)
    on_progress("Getting prices")
    band = price_band(target.price_cents) if same_price_band else None
    picked = pick_comparables(steam, scored, band)
    found = fetch_outcomes(conn, steam, [c.app_id for c in picked], today, on_progress)
    on_progress("Getting reviews for the checked game")
    target_outcome = _target_outcome(steam, target)
    attention = _target_interest(conn, http, target, today)
    launch = (
        interest.launch_estimates(conn, target.app_id, attention)
        if target.app_id is not None and _new_or_upcoming(target_outcome, today)
        else []
    )
    # With too few similar games to measure growth from, every saved game's growth is used.
    found_outcomes = list(found.values())
    growth_pool = (
        outcomes.load_all_outcomes(conn)
        if launch and not outcomes.can_grow(found_outcomes)
        else None
    )
    logger.info("Checked %s against %d similar games", target.name, len(found))
    return build_result(
        target,
        target_outcome,
        [(c, found[c.app_id]) for c in picked if c.app_id in found],
        tag_names,
        search_tags=search_tags,
        candidates_checked=len(scored),
        same_price_band=same_price_band,
        today=today,
        attention=attention,
        source=source,
        launch=launch,
        growth_pool=growth_pool,
    )


def _candidate_items(
    conn: psycopg.Connection,
    steam: SteamClient,
    target: Target,
    search_tags: tuple[int, ...],
    generic: AbstractSet[int],
    today: date,
) -> tuple[list[StoreItem], str]:
    """Gets the games to score: from the catalog once it's built, else from store searches.

    The catalog is searched with the specific tags only. Generic ones like "Online Co-Op" would
    pull in most of the store, and they still count when scoring.

    Args:
        conn: Database connection.
        steam: The Steam client.
        target: The game or idea being checked.
        search_tags: Tags from choose_search_tags().
        generic: Tags that count for less.
        today: Today's date.

    Returns:
        (the games, "catalog" or "store sample").

    Raises:
        HttpError: If a store search failed.
    """
    if catalog.is_ready(conn):
        specific = [tag for tag in search_tags if tag not in generic]
        found = catalog.candidates(conn, specific, today, MIN_AGE_DAYS)
        return [item for item in found if item.app_id != target.app_id], "catalog"
    candidate_ids = sample_candidates(steam, search_queries(search_tags, generic))
    items = steam.get_store_items(a for a in candidate_ids if a != target.app_id)
    return list(items.values()), "store sample"


def _target_interest(
    conn: psycopg.Connection, http: HttpClient | None, target: Target, today: date
) -> dict[str, object]:
    """Gets a Steam game's followers (read fresh and saved) and its newest wishlist rank.

    Args:
        conn: Database connection.
        http: The shared HttpClient, or None to use only what's saved.
        target: The game or idea being checked.
        today: Today's date.

    Returns:
        What interest.latest() returns, or an empty dict for an idea.
    """
    if target.app_id is None:
        return {}
    if http is not None:
        try:
            followers = community.fetch_follower_count(http, target.app_id)
        except HttpError as exc:
            logger.warning("Couldn't read followers for app %d: %s", target.app_id, exc)
            followers = None
        if followers is not None:
            interest.save_followers(conn, target.app_id, followers, today)
    return interest.latest(conn, target.app_id)


def _new_or_upcoming(target_outcome: Outcome | None, today: date) -> bool:
    """Checks whether a game is not out yet or in its first FOLLOWERS_UNTIL_DAYS.

    Args:
        target_outcome: The game's reviews by month, if it's out.
        today: Today's date.

    Returns:
        True if its followers and wishlist rank should set the forecast.
    """
    return (
        target_outcome is None or (today - target_outcome.launch_date).days < FOLLOWERS_UNTIL_DAYS
    )


def _target_dict(
    target: Target, target_outcome: Outcome | None, tag_names: Mapping[int, str], today: date
) -> dict[str, object]:
    """Describes the target for the result.

    Args:
        target: The game or idea being checked.
        target_outcome: Its reviews by month, if it's out.
        tag_names: Tag ID to name.
        today: Today's date.

    Returns:
        JSON-ready data about the target.
    """
    launch = target_outcome.launch_date if target_outcome else target.launch_date
    return {
        "name": target.name,
        "app_id": target.app_id,
        "tags": [tag_names.get(tag, str(tag)) for tag in list(target.profile)[:TAGS_SHOWN]],
        "price_cents": target.price_cents,
        "price_band": price_band(target.price_cents),
        "launch_date": launch.isoformat() if launch else None,
        "age_months": round(outcomes.months_between(launch, today), 1) if launch else None,
        "age_days": (today - launch).days if launch else None,
        "reviews_so_far": target_outcome.year_one if target_outcome else None,
        "reviews_by_month": list(target_outcome.reviews_by_month) if target_outcome else None,
    }


def _comparable_dict(comparable: Comparable, outcome: Outcome) -> dict[str, object]:
    """Describes one comparable game for the result.

    Args:
        comparable: The game.
        outcome: Its first-year reviews.

    Returns:
        JSON-ready data about the game.
    """
    data = asdict(comparable)
    data["launch_date"] = comparable.launch_date.isoformat() if comparable.launch_date else None
    data["year_one_reviews"] = outcome.year_one
    data["reviews_by_month"] = list(outcome.reviews_by_month)
    return data


def _forecast(
    target_outcome: Outcome | None,
    found: list[Outcome],
    today: date,
    launch_week: tuple[int, int, int] | None = None,
    growth_pool: list[Outcome] | None = None,
) -> list[dict[str, object]]:
    """Forecasts the target's running review totals at 1, 3, 6 and 12 months after launch.

    A game not out yet, or in its first FOLLOWERS_UNTIL_DAYS, grows from its launch-week guess
    (followers and wishlist rank) when there is one. Past that, a game grows from its own
    reviews. With neither, it gets what similar games had.

    Args:
        target_outcome: The target's reviews by month, if it's out.
        found: The similar games' first-year reviews.
        today: Today's date.
        launch_week: Launch-week reviews (low, likely, high) for a game that isn't out yet.
        growth_pool: Games to measure growth after launch from, instead of ``found``.

    Returns:
        One dict per forecast, with "due_date": the day it can be checked (None until the game
        has a launch date).
    """
    pool = found if growth_pool is None else growth_pool
    if target_outcome is None:
        forecasts = outcomes.launch_forecast(launch_week, pool) if launch_week else ()
        forecasts = forecasts or outcomes.base_forecast(found)
        return [{**asdict(f), "due_date": None} for f in forecasts]
    age = outcomes.months_between(target_outcome.launch_date, today)
    forecasts = ()
    if launch_week and _new_or_upcoming(target_outcome, today):
        forecasts = outcomes.at_least(
            outcomes.launch_forecast(launch_week, pool), target_outcome.year_one
        )
    forecasts = forecasts or outcomes.growth_forecast(target_outcome.year_one, age, found)
    return [
        {**asdict(f), "due_date": due_date(target_outcome.launch_date, f.month).isoformat()}
        for f in forecasts
    ]


def due_date(launch: date, month: int) -> date:
    """Works out the day a forecast for ``month`` months after launch can be checked.

    Args:
        launch: The launch date.
        month: Months after launch.

    Returns:
        The date.
    """
    return launch + timedelta(days=math.ceil(month * outcomes.DAYS_PER_MONTH))


def actuals(steam: SteamClient, app_id: int, today: date) -> dict[str, object]:
    """Gets a game's real review totals at the forecast points that have passed.

    Args:
        steam: The Steam client.
        app_id: Steam app ID.
        today: Today's date.

    Returns:
        {"launch_date": ..., "actuals": [{"month", "reviews", "due_date"}]}. The launch date is
        None (and the list empty) if the game isn't out or has no review graph.

    Raises:
        HttpError: If the request failed.
    """
    outcome = outcomes.outcome_from_histogram(steam.get_review_histogram(app_id))
    if outcome is None or outcome.launch_date > today:
        return {"launch_date": None, "actuals": []}
    real = outcomes.actual_reviews(outcome, today)
    return {
        "launch_date": outcome.launch_date.isoformat(),
        "actuals": [
            {
                "month": month,
                "reviews": reviews,
                "due_date": due_date(outcome.launch_date, month).isoformat(),
            }
            for month, reviews in real.items()
        ],
    }


def _plain(value: object) -> object:
    """Turns a dataclass (or None) into JSON-ready data.

    Args:
        value: A dataclass from outcomes.py, or None.

    Returns:
        A dict, or None.
    """
    return None if value is None else asdict(value)


def build_result(
    target: Target,
    target_outcome: Outcome | None,
    comparables: list[tuple[Comparable, Outcome]],
    tag_names: Mapping[int, str],
    *,
    search_tags: tuple[int, ...],
    candidates_checked: int,
    same_price_band: bool,
    today: date,
    attention: Mapping[str, object] | None = None,
    source: str = "store sample",
    launch: Sequence[interest.Estimate] = (),
    growth_pool: list[Outcome] | None = None,
) -> dict[str, object]:
    """Puts a check's result together as plain data, ready to save as JSON.

    Args:
        target: The game or idea being checked.
        target_outcome: Its reviews by month, if it's out.
        comparables: The similar games and their first-year reviews, closest first.
        tag_names: Tag ID to name.
        search_tags: The tags the store search used.
        candidates_checked: How many games in the 1 to 6 year range were scored.
        same_price_band: Whether only games in the target's price band were kept.
        today: Today's date.
        attention: The target's followers and wishlist rank, from interest.latest().
        source: Where the similar games came from: "catalog" or "store sample".
        launch: Launch-week estimates from followers and wishlist rank, for a game that isn't
            out yet.
        growth_pool: Every saved game, used for growth after launch when the similar games are
            too few. None to use the similar games.

    Returns:
        A dict with "target", "summary" (first-year reviews of the similar games), "pace"
        (only for a game out at least MIN_PACE_DAYS), "forecast" (running review totals 1, 3,
        6 and 12 months after launch), "launch_week" (the combined launch-week guess and the
        estimates behind it, or None), "comparables", and details about how the check ran.
    """
    found = [outcome for _, outcome in comparables]
    week = interest.combined_launch_week(launch)
    pace = None
    if target_outcome is not None and (today - target_outcome.launch_date).days >= MIN_PACE_DAYS:
        age = outcomes.months_between(target_outcome.launch_date, today)
        pace = outcomes.pace(target_outcome.year_one, age, found)
    return {
        "forecast": _forecast(target_outcome, found, today, week, growth_pool),
        "launch_week": (
            {
                "low": week[0],
                "mid": week[1],
                "high": week[2],
                "first_month_per_week": outcomes.FIRST_MONTH_PER_LAUNCH_WEEK,
                "growth_from": "similar games" if growth_pool is None else "all saved games",
                "estimates": [asdict(e) for e in launch],
            }
            if week
            else None
        ),
        "target": {**_target_dict(target, target_outcome, tag_names, today), **(attention or {})},
        "candidates_source": source,
        "summary": _plain(outcomes.summarize([o.year_one for o in found])),
        "pace": _plain(pace),
        "comparables": [_comparable_dict(c, o) for c, o in comparables],
        "search_tags": [tag_names.get(tag, str(tag)) for tag in search_tags],
        "candidates_checked": candidates_checked,
        "min_similarity_pct": MIN_SIMILARITY_PCT,
        "similarity_median": (
            round(outcomes.percentile([c.similarity_pct for c, _ in comparables], 50), 1)
            if comparables
            else None
        ),
        "same_price_band": same_price_band,
        "checked_on": today.isoformat(),
    }
