"""Saves, lists, and deletes game groups in the database.

A group lives in the ``segments`` table. Its seed games go in ``segment_seeds``, and every game
in it (seeds included) goes in ``game_segments`` with its similarity score. Saving a group also
makes sure each of its games has a row in ``games`` and its current tags in ``game_tags``. The
daily collector fills in the rest of the game details later.

None of these functions commit on their own. Run them inside ``with conn.transaction():`` so a
save either fully happens or doesn't happen at all.

Typical usage example:

  with db.connect(db.database_url()) as conn, conn.transaction():
      segment_id = save_group(conn, slug="cozy_farming", name="Cozy Farming",
                              preview=preview, tag_names=tag_names)
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

import psycopg

from collector.similarity import GroupPreview, GroupSettings, Match

_NOT_SLUG_CHARS = re.compile(r"[^a-z0-9]+")

_LIST_GROUPS_SQL = """
SELECT s.segment_id, s.slug, s.name, s.description, s.max_games,
       s.required_tag_ids, s.excluded_tag_ids,
       COALESCE(
           (SELECT array_agg(ss.app_id ORDER BY ss.added_at, ss.app_id)
            FROM segment_seeds ss WHERE ss.segment_id = s.segment_id),
           '{}') AS seed_app_ids,
       COALESCE(
           (SELECT array_agg(g.name ORDER BY ss.added_at, ss.app_id)
            FROM segment_seeds ss JOIN games g USING (app_id)
            WHERE ss.segment_id = s.segment_id),
           '{}') AS seed_names,
       (SELECT count(*) FROM game_segments gs WHERE gs.segment_id = s.segment_id) AS game_count
FROM segments s
ORDER BY s.name
"""

_UPSERT_SEGMENT_SQL = """
INSERT INTO segments (slug, name, description, max_games, required_tag_ids, excluded_tag_ids)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (slug) DO UPDATE SET
    name = EXCLUDED.name,
    description = EXCLUDED.description,
    max_games = EXCLUDED.max_games,
    required_tag_ids = EXCLUDED.required_tag_ids,
    excluded_tag_ids = EXCLUDED.excluded_tag_ids,
    updated_at = now()
RETURNING segment_id
"""


@dataclass(frozen=True)
class Group:
    """A saved group, as stored in the database.

    Attributes:
        segment_id: The group's ID in the segments table.
        slug: Short lowercase key, like ``cozy_farming``.
        name: Display name, like ``Cozy Farming``.
        description: Optional note about the group.
        max_games: The most games the group can have.
        required_tag_ids: Tags every game in the group must have.
        excluded_tag_ids: Tags that keep a game out of the group.
        seed_app_ids: The seed games, in the order they were added.
        seed_names: Names of the seed games, in the same order.
        game_count: How many games are in the group right now, seeds included.
    """

    segment_id: int
    slug: str
    name: str
    description: str | None
    max_games: int
    required_tag_ids: tuple[int, ...]
    excluded_tag_ids: tuple[int, ...]
    seed_app_ids: tuple[int, ...]
    seed_names: tuple[str, ...]
    game_count: int

    def settings(self) -> GroupSettings:
        """Turns the saved group back into settings for making a new preview.

        Returns:
            The group's settings.

        Raises:
            ValueError: If the saved group doesn't have a valid number of seeds.
        """
        return GroupSettings(
            seed_app_ids=self.seed_app_ids,
            required_tag_ids=self.required_tag_ids,
            excluded_tag_ids=self.excluded_tag_ids,
            max_games=self.max_games,
        )


def slugify(name: str) -> str:
    """Makes a slug from a group name, like ``"Cozy Farming!"`` to ``"cozy_farming"``.

    Args:
        name: The group's display name.

    Returns:
        Lowercase letters and numbers, with single underscores between words.

    Raises:
        ValueError: If the name doesn't have any letters or numbers.
    """
    slug = _NOT_SLUG_CHARS.sub("_", name.lower()).strip("_")
    if not slug:
        raise ValueError("The group name needs at least one letter or number.")
    return slug


def list_groups(conn: psycopg.Connection) -> list[Group]:
    """Gets every saved group, sorted by name.

    Args:
        conn: An open database connection.

    Returns:
        The groups.

    Raises:
        psycopg.Error: If the query failed.
    """
    with conn.cursor() as cur:
        cur.execute(_LIST_GROUPS_SQL)
        rows = cur.fetchall()
    return [
        Group(
            segment_id=row[0],
            slug=row[1],
            name=row[2],
            description=row[3],
            max_games=row[4],
            required_tag_ids=tuple(row[5]),
            excluded_tag_ids=tuple(row[6]),
            seed_app_ids=tuple(row[7]),
            seed_names=tuple(row[8]),
            game_count=row[9],
        )
        for row in rows
    ]


def _upsert_tags(cur: psycopg.Cursor, matches: list[Match], tag_names: Mapping[int, str]) -> None:
    """Makes sure every tag used by the group's games is in the tags table.

    Args:
        cur: An open cursor.
        matches: The group's games.
        tag_names: Tag ID to name. Tags missing from it get a placeholder name.
    """
    tag_ids = sorted({tag for match in matches for tag in match.tag_weights})
    cur.executemany(
        "INSERT INTO tags (tag_id, name) VALUES (%s, %s) "
        "ON CONFLICT (tag_id) DO UPDATE SET name = EXCLUDED.name, updated_at = now()",
        [(tag, tag_names.get(tag, f"Tag {tag}")) for tag in tag_ids],
    )


def _upsert_games(cur: psycopg.Cursor, matches: list[Match]) -> None:
    """Makes sure every game in the group has a row in the games table.

    Only the name is set here. The daily collector fills in the other details.

    Args:
        cur: An open cursor.
        matches: The group's games.
    """
    cur.executemany(
        "INSERT INTO games (app_id, name) VALUES (%s, %s) "
        "ON CONFLICT (app_id) DO UPDATE SET name = EXCLUDED.name",
        [(match.app_id, match.name) for match in matches],
    )


def _replace_game_tags(cur: psycopg.Cursor, matches: list[Match]) -> None:
    """Swaps in the current top tags for each of the group's games.

    Args:
        cur: An open cursor.
        matches: The group's games. Their tag weights are already sorted strongest first.
    """
    app_ids = [match.app_id for match in matches]
    cur.execute("DELETE FROM game_tags WHERE app_id = ANY(%s)", (app_ids,))
    cur.executemany(
        "INSERT INTO game_tags (app_id, tag_id, weight, tag_rank) VALUES (%s, %s, %s, %s)",
        [
            (match.app_id, tag, weight, rank)
            for match in matches
            for rank, (tag, weight) in enumerate(match.tag_weights.items(), start=1)
        ],
    )


def _replace_members(cur: psycopg.Cursor, segment_id: int, matches: list[Match]) -> None:
    """Swaps in the group's seed list and game list.

    Args:
        cur: An open cursor.
        segment_id: The group's ID.
        matches: The group's games, seeds included.
    """
    cur.execute("DELETE FROM segment_seeds WHERE segment_id = %s", (segment_id,))
    cur.executemany(
        "INSERT INTO segment_seeds (segment_id, app_id) VALUES (%s, %s)",
        [(segment_id, match.app_id) for match in matches if match.is_seed],
    )
    cur.execute("DELETE FROM game_segments WHERE segment_id = %s", (segment_id,))
    cur.executemany(
        "INSERT INTO game_segments (app_id, segment_id, similarity_pct, is_seed) "
        "VALUES (%s, %s, %s, %s)",
        [(m.app_id, segment_id, m.similarity_pct, m.is_seed) for m in matches],
    )


def save_group(
    conn: psycopg.Connection,
    *,
    slug: str,
    name: str,
    preview: GroupPreview,
    tag_names: Mapping[int, str],
    description: str | None = None,
) -> int:
    """Saves a group and its games. Makes a new group, or replaces the one with this slug.

    Run this inside ``with conn.transaction():``, so a failed save doesn't leave half a group.

    Args:
        conn: An open database connection.
        slug: The group's slug. Saving with an existing slug updates that group.
        name: The group's display name.
        preview: The preview to save, from similarity.build_preview().
        tag_names: Tag ID to name, for the tags table.
        description: Optional note about the group.

    Returns:
        The group's segment_id.

    Raises:
        psycopg.Error: If a query failed.
    """
    settings = preview.settings
    with conn.cursor() as cur:
        cur.execute(
            _UPSERT_SEGMENT_SQL,
            (
                slug,
                name,
                description,
                settings.max_games,
                list(settings.required_tag_ids),
                list(settings.excluded_tag_ids),
            ),
        )
        segment_id = cur.fetchone()[0]
        _upsert_tags(cur, preview.matches, tag_names)
        _upsert_games(cur, preview.matches)
        _replace_game_tags(cur, preview.matches)
        _replace_members(cur, segment_id, preview.matches)
        _upsert_review_snapshots(cur, preview.matches)
    return segment_id


def _upsert_review_snapshots(cur: psycopg.Cursor, matches: list[Match]) -> None:
    """Saves each game's current store rating as part of today's snapshot.

    We already have the rating from matching, so saving it means a new group's page shows
    ratings right away instead of waiting for the daily collector. Only the rating columns are
    touched, so any other numbers already saved for today stay as they are.

    Args:
        cur: An open cursor.
        matches: The group's games.
    """
    cur.executemany(
        "INSERT INTO game_snapshots"
        " (app_id, snapshot_date, review_count, review_pct_positive, review_score_label)"
        " VALUES (%s, (now() AT TIME ZONE 'utc')::date, %s, %s, %s)"
        " ON CONFLICT (app_id, snapshot_date) DO UPDATE SET"
        " review_count = EXCLUDED.review_count,"
        " review_pct_positive = EXCLUDED.review_pct_positive,"
        " review_score_label = EXCLUDED.review_score_label",
        [
            (m.app_id, m.reviews.review_count, m.reviews.pct_positive, m.reviews.score_label)
            for m in matches
            if m.reviews is not None
        ],
    )


def delete_group(conn: psycopg.Connection, segment_id: int) -> None:
    """Deletes one group, along with its seed list and game list.

    The games themselves and their daily numbers stay, since other groups might use them.

    Args:
        conn: An open database connection.
        segment_id: The ID of the group to delete.

    Raises:
        psycopg.Error: If the query failed.
    """
    with conn.cursor() as cur:
        cur.execute("DELETE FROM segments WHERE segment_id = %s", (segment_id,))
