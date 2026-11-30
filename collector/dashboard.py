"""Gets the numbers for the groups page and each group's page, and builds the CSV export.

Most of the numbers come from ``game_snapshots`` (one row per game per day), so the charts and
trends fill in as the daily collector runs. Anything that isn't there yet comes back as None or
an empty list, and the page shows that it's still waiting on data.

Typical usage example:

  with db.connect(db.database_url()) as conn:
      page = group_page(conn, "roguelike_deckbuilders")
      csv_text = games_csv(page.games)
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import date

import psycopg

from collector import review_words
from collector.similarity import GENERIC_TAG_NAMES

CHART_DAYS = 30
MOVERS_SHOWN = 4
MOVER_MIN_PEAK = 50  # Ignore games this small, since tiny numbers swing wildly.
TAGS_SHOWN = 8
CARD_TAGS_SHOWN = 3
# Tags like "Singleplayer" don't say what a group has in common, so they're left out.
_GENERIC = sorted(GENERIC_TAG_NAMES)
MIN_RECENT_REVIEWS = 10  # Fewer saved reviews than this is too few for a "recent" rating.

_CARDS_SQL = """
SELECT s.slug, s.name,
       (SELECT count(*) FROM game_segments gs WHERE gs.segment_id = s.segment_id) AS game_count,
       COALESCE((SELECT array_agg(g.name ORDER BY ss.added_at, ss.app_id)
                 FROM segment_seeds ss JOIN games g USING (app_id)
                 WHERE ss.segment_id = s.segment_id), '{}') AS seed_names,
       COALESCE((SELECT array_agg(name ORDER BY total DESC, name)
                 FROM (SELECT t.name, sum(gt.weight) AS total
                       FROM game_segments gs
                       JOIN game_tags gt USING (app_id)
                       JOIN tags t USING (tag_id)
                       WHERE gs.segment_id = s.segment_id AND t.name <> ALL(%s)
                       GROUP BY t.name
                       ORDER BY total DESC, t.name
                       LIMIT %s) top), '{}') AS top_tags
FROM segments s
ORDER BY s.name
"""

_GROUP_SQL = """
SELECT s.segment_id, s.slug, s.name, s.max_games, s.required_tag_ids, s.excluded_tag_ids,
       s.updated_at::date
FROM segments s WHERE s.slug = %s
"""

_SEEDS_SQL = """
SELECT g.app_id, g.name FROM segment_seeds ss JOIN games g USING (app_id)
WHERE ss.segment_id = %s ORDER BY ss.added_at, ss.app_id
"""

# The latest snapshot that has each number, so a newer row with only some numbers filled in
# doesn't hide an older reading.
_GAMES_SQL = """
SELECT g.app_id, g.name, gs.is_seed, gs.similarity_pct,
       peak.value, rating.review_pct_positive, rating.review_count,
       price.price_final_cents, price.discount_pct, price.currency,
       recent.pct, recent.n,
       spy.owners_low, spy.owners_high, spy.playtime_median_minutes,
       g.release_date
FROM game_segments gs
JOIN games g USING (app_id)
LEFT JOIN LATERAL (
    SELECT COALESCE(players_peak, players_current) AS value FROM game_snapshots s
    WHERE s.app_id = gs.app_id AND COALESCE(players_peak, players_current) IS NOT NULL
      AND s.snapshot_date < (now() AT TIME ZONE 'utc')::date
    ORDER BY snapshot_date DESC LIMIT 1) peak ON true
LEFT JOIN LATERAL (
    SELECT review_pct_positive, review_count FROM game_snapshots s
    WHERE s.app_id = gs.app_id AND review_pct_positive IS NOT NULL
    ORDER BY snapshot_date DESC LIMIT 1) rating ON true
LEFT JOIN LATERAL (
    SELECT price_final_cents, discount_pct, currency FROM game_snapshots s
    WHERE s.app_id = gs.app_id AND price_final_cents IS NOT NULL
    ORDER BY snapshot_date DESC LIMIT 1) price ON true
LEFT JOIN LATERAL (
    SELECT round(100.0 * avg(recommended::int))::int AS pct, count(*) AS n FROM reviews r
    WHERE r.app_id = gs.app_id) recent ON true
LEFT JOIN LATERAL (
    SELECT owners_low, owners_high, playtime_median_minutes FROM game_snapshots s
    WHERE s.app_id = gs.app_id AND owners_high IS NOT NULL
    ORDER BY snapshot_date DESC LIMIT 1) spy ON true
WHERE gs.segment_id = %s
ORDER BY gs.is_seed DESC, gs.similarity_pct DESC NULLS LAST, g.name
"""

# The chart, movers and peak column only use finished days: today is still going.
_SERIES_SQL = """
SELECT s.snapshot_date, sum(COALESCE(s.players_peak, s.players_current))::int
FROM game_snapshots s JOIN game_segments gs USING (app_id)
WHERE gs.segment_id = %s
  AND s.snapshot_date >= (now() AT TIME ZONE 'utc')::date - %s
  AND s.snapshot_date < (now() AT TIME ZONE 'utc')::date
  AND COALESCE(s.players_peak, s.players_current) IS NOT NULL
GROUP BY s.snapshot_date
ORDER BY s.snapshot_date
"""

# Average daily peak over the last 7 days compared with the 7 days before that.
_MOVERS_SQL = """
WITH weeks AS (
    SELECT s.app_id,
           avg(COALESCE(s.players_peak, s.players_current)) FILTER (
               WHERE s.snapshot_date >= (now() AT TIME ZONE 'utc')::date - 7
                 AND s.snapshot_date < (now() AT TIME ZONE 'utc')::date) AS this_week,
           avg(COALESCE(s.players_peak, s.players_current)) FILTER (
               WHERE s.snapshot_date >= (now() AT TIME ZONE 'utc')::date - 14
                 AND s.snapshot_date < (now() AT TIME ZONE 'utc')::date - 7) AS last_week
    FROM game_snapshots s JOIN game_segments gs USING (app_id)
    WHERE gs.segment_id = %s
    GROUP BY s.app_id
)
SELECT w.app_id, g.name, round(w.this_week)::int,
       round(100.0 * (w.this_week - w.last_week) / w.last_week, 1)::float
FROM weeks w JOIN games g USING (app_id)
WHERE w.last_week >= %s AND w.this_week IS NOT NULL
ORDER BY abs(w.this_week - w.last_week) / w.last_week DESC, g.name
LIMIT %s
"""

_TAGS_SQL = """
SELECT t.name FROM game_segments gs
JOIN game_tags gt USING (app_id) JOIN tags t USING (tag_id)
WHERE gs.segment_id = %s AND t.name <> ALL(%s)
GROUP BY t.name ORDER BY sum(gt.weight) DESC, t.name LIMIT %s
"""

_REVIEWS_SQL = """
SELECT r.recommended, r.review_text FROM reviews r JOIN game_segments gs USING (app_id)
WHERE gs.segment_id = %s
"""


@dataclass(frozen=True)
class GroupCard:
    """What the groups page shows for one group.

    Attributes:
        slug: The group's key, used in links.
        name: Display name.
        game_count: How many games are in the group.
        seed_names: Names of the games picked to make the group.
        top_tags: The group's strongest tags, at most 3.
    """

    slug: str
    name: str
    game_count: int
    seed_names: list[str]
    top_tags: list[str]


@dataclass(frozen=True)
class GameRow:
    """One game on a group's page, with its latest numbers.

    Attributes:
        app_id: Steam app ID.
        name: Game name.
        is_seed: True if it's one of the games picked to make the group.
        similarity_pct: How close it is to the group, 0 to 100.
        peak_players: Latest daily peak (or current) player count.
        rating_pct: All-time percent positive reviews.
        recent_pct: Percent positive among the newest reviews we saved.
        review_count: All-time number of reviews.
        price_cents: Current price in cents, or None if free or unknown.
        discount_pct: Current discount, 0 to 100.
        currency: Currency of the price.
        owners_low: Low end of SteamSpy's owner estimate.
        owners_high: High end of SteamSpy's owner estimate.
        playtime_median_minutes: SteamSpy's median playtime.
        release_date: When it came out, as YYYY-MM-DD.
    """

    app_id: int
    name: str
    is_seed: bool
    similarity_pct: float | None
    peak_players: int | None
    rating_pct: int | None
    recent_pct: int | None
    review_count: int | None
    price_cents: int | None
    discount_pct: int | None
    currency: str | None
    owners_low: int | None
    owners_high: int | None
    playtime_median_minutes: int | None
    release_date: str | None


@dataclass(frozen=True)
class GroupStats:
    """The headline numbers at the top of a group's page.

    Attributes:
        peak_players: Group's total daily peak on the latest day we have.
        peak_change_pct: Change from 7 days before that, if we have that day.
        avg_rating_pct: Average all-time rating of the games that have one.
        games_tracked: Number of games in the group.
        seeds: Number of picked games.
        avg_price_cents: Average price of the games that cost money.
        on_sale: How many games are discounted right now.
    """

    peak_players: int | None
    peak_change_pct: float | None
    avg_rating_pct: int | None
    games_tracked: int
    seeds: int
    avg_price_cents: int | None
    on_sale: int


@dataclass
class GroupPage:
    """Everything a group's page shows.

    Attributes:
        slug: The group's key.
        name: Display name.
        updated_on: When the group was last saved, as YYYY-MM-DD.
        max_games: The most games the group can hold.
        required_tag_ids: Tags every game must have.
        excluded_tag_ids: Tags that keep games out.
        seeds: The picked games, as {"app_id", "name"} dicts.
        stats: The headline numbers.
        players_series: Daily total peak players, as {"date", "players"} dicts.
        likes: Phrases from positive reviews, as {"text", "reviews"} dicts.
        dislikes: Phrases from negative reviews, as {"text", "reviews"} dicts.
        review_count: How many saved reviews the likes and dislikes come from.
        movers: Biggest changes in players this week, as {"app_id", "name", "peak",
            "change_pct"} dicts.
        top_tags: The group's strongest tags.
        games: Every game in the group, seeds first, then by similarity.
    """

    slug: str
    name: str
    updated_on: str
    max_games: int
    required_tag_ids: list[int]
    excluded_tag_ids: list[int]
    seeds: list[dict[str, object]]
    stats: GroupStats
    players_series: list[dict[str, object]] = field(default_factory=list)
    likes: list[dict[str, object]] = field(default_factory=list)
    dislikes: list[dict[str, object]] = field(default_factory=list)
    review_count: int = 0
    movers: list[dict[str, object]] = field(default_factory=list)
    top_tags: list[str] = field(default_factory=list)
    games: list[GameRow] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        """Turns the page into plain dicts and lists, ready to send as JSON.

        Returns:
            The page as a dict.
        """
        return asdict(self)


def group_cards(conn: psycopg.Connection) -> list[GroupCard]:
    """Gets the cards for the groups page.

    Args:
        conn: An open database connection.

    Returns:
        One card per group, sorted by name.

    Raises:
        psycopg.Error: If the query failed.
    """
    rows = conn.execute(_CARDS_SQL, (_GENERIC, CARD_TAGS_SHOWN)).fetchall()
    return [GroupCard(r[0], r[1], r[2], list(r[3]), list(r[4])) for r in rows]


def _game_row(row: Sequence[object]) -> GameRow:
    """Turns one row from _GAMES_SQL into a GameRow.

    Args:
        row: The database row.

    Returns:
        The game row.
    """
    similarity = float(row[3]) if row[3] is not None else None
    released = row[15].isoformat() if isinstance(row[15], date) else None
    return GameRow(
        app_id=row[0],
        name=row[1],
        is_seed=row[2],
        similarity_pct=similarity,
        peak_players=row[4],
        rating_pct=row[5],
        recent_pct=row[10] if (row[11] or 0) >= MIN_RECENT_REVIEWS else None,
        review_count=row[6],
        price_cents=row[7],
        discount_pct=row[8],
        currency=row[9].strip() if isinstance(row[9], str) else None,
        owners_low=row[12],
        owners_high=row[13],
        playtime_median_minutes=row[14],
        release_date=released,
    )


def compute_stats(games: list[GameRow], series: list[tuple[date, int]]) -> GroupStats:
    """Works out the headline numbers from the games and the daily players series.

    Args:
        games: The group's games.
        series: (day, total peak players) pairs, oldest first.

    Returns:
        The stats.
    """
    ratings = [g.rating_pct for g in games if g.rating_pct is not None]
    prices = [g.price_cents for g in games if g.price_cents]
    by_day = dict(series)
    latest_day, latest = series[-1] if series else (None, None)
    week_before = by_day.get(date.fromordinal(latest_day.toordinal() - 7)) if latest_day else None
    change = (
        round(100 * (latest - week_before) / week_before, 1) if latest and week_before else None
    )
    return GroupStats(
        peak_players=latest,
        peak_change_pct=change,
        avg_rating_pct=round(sum(ratings) / len(ratings)) if ratings else None,
        games_tracked=len(games),
        seeds=sum(g.is_seed for g in games),
        avg_price_cents=round(sum(prices) / len(prices)) if prices else None,
        on_sale=sum(1 for g in games if (g.discount_pct or 0) > 0),
    )


def _likes_and_dislikes(conn: psycopg.Connection, segment_id: int) -> tuple[list, list, int]:
    """Compares the words in the group's positive and negative reviews.

    Args:
        conn: An open database connection.
        segment_id: The group's ID.

    Returns:
        A (likes, dislikes, number of reviews used) tuple. Likes and dislikes are lists of
        {"text", "reviews"} dicts.
    """
    reviews = [(bool(r[0]), r[1]) for r in conn.execute(_REVIEWS_SQL, (segment_id,)).fetchall()]
    likes, dislikes = review_words.compare_reviews(reviews)
    return [asdict(p) for p in likes], [asdict(p) for p in dislikes], len(reviews)


def group_page(conn: psycopg.Connection, slug: str) -> GroupPage | None:
    """Gets everything a group's page shows.

    Args:
        conn: An open database connection.
        slug: The group's key.

    Returns:
        The page, or None if there's no group with that slug.

    Raises:
        psycopg.Error: If a query failed.
    """
    group = conn.execute(_GROUP_SQL, (slug,)).fetchone()
    if group is None:
        return None
    segment_id = group[0]
    games = [_game_row(r) for r in conn.execute(_GAMES_SQL, (segment_id,)).fetchall()]
    series = [(r[0], r[1]) for r in conn.execute(_SERIES_SQL, (segment_id, CHART_DAYS)).fetchall()]
    movers = conn.execute(_MOVERS_SQL, (segment_id, MOVER_MIN_PEAK, MOVERS_SHOWN)).fetchall()
    likes, dislikes, review_count = _likes_and_dislikes(conn, segment_id)
    return GroupPage(
        slug=group[1],
        name=group[2],
        updated_on=group[6].isoformat(),
        max_games=group[3],
        required_tag_ids=list(group[4]),
        excluded_tag_ids=list(group[5]),
        seeds=[{"app_id": r[0], "name": r[1]} for r in conn.execute(_SEEDS_SQL, (segment_id,))],
        stats=compute_stats(games, series),
        players_series=[{"date": d.isoformat(), "players": n} for d, n in series],
        likes=likes,
        dislikes=dislikes,
        review_count=review_count,
        movers=[{"app_id": m[0], "name": m[1], "peak": m[2], "change_pct": m[3]} for m in movers],
        top_tags=[r[0] for r in conn.execute(_TAGS_SQL, (segment_id, _GENERIC, TAGS_SHOWN))],
        games=games,
    )


EXPORT_COLUMNS = (
    "app_id",
    "name",
    "is_seed",
    "similarity_pct",
    "peak_players",
    "rating_pct",
    "recent_pct",
    "review_count",
    "price_cents",
    "discount_pct",
    "currency",
    "owners_low",
    "owners_high",
    "playtime_median_minutes",
    "release_date",
)


def games_csv(games: list[GameRow]) -> str:
    """Writes a group's games as CSV text, one row per game.

    Args:
        games: The group's games.

    Returns:
        The CSV text, with a header row. Missing numbers are left blank.
    """
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(EXPORT_COLUMNS)
    for game in games:
        values = asdict(game)
        writer.writerow(["" if values[c] is None else values[c] for c in EXPORT_COLUMNS])
    return out.getvalue()
