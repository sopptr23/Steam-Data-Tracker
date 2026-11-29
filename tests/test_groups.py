"""Tests for saving, listing, and deleting groups, using a fake database connection."""

import pytest

from collector import groups
from collector.similarity import GroupPreview, GroupSettings, Match


class RecordingCursor:
    """A fake psycopg cursor that writes down every statement.

    Attributes:
        statements: Every (sql, params) pair from execute(), and (sql, rows) from executemany().
        rows: What fetchone() and fetchall() hand back.
    """

    def __init__(self, rows=None):
        """Sets up the cursor.

        Args:
            rows: Rows for fetchone() and fetchall() to return.
        """
        self.statements = []
        self.rows = rows or [(42,)]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        """Writes down one statement.

        Args:
            sql: The SQL.
            params: The query parameters.
        """
        self.statements.append((" ".join(sql.split()), params))

    def executemany(self, sql, rows):
        """Writes down a statement that runs once per row.

        Args:
            sql: The SQL.
            rows: The parameters for each run.
        """
        self.statements.append((" ".join(sql.split()), list(rows)))

    def fetchone(self):
        """Gets the first saved row.

        Returns:
            The first row.
        """
        return self.rows[0]

    def fetchall(self):
        """Gets all the saved rows.

        Returns:
            The rows.
        """
        return self.rows


class RecordingConnection:
    """A fake psycopg connection that always hands out the same RecordingCursor.

    Attributes:
        cur: The cursor.
    """

    def __init__(self, rows=None):
        """Sets up the connection.

        Args:
            rows: Rows for the cursor to return.
        """
        self.cur = RecordingCursor(rows)

    def cursor(self):
        """Gets the cursor.

        Returns:
            The RecordingCursor.
        """
        return self.cur


def statement(cur, starts_with):
    """Finds the parameters of the first statement that starts with some SQL.

    Args:
        cur: The RecordingCursor.
        starts_with: The start of the SQL to look for.

    Returns:
        The parameters (or rows) of that statement.
    """
    return next(params for sql, params in cur.statements if sql.startswith(starts_with))


def make_preview():
    """Makes a small preview with two seeds and one similar game.

    Returns:
        The GroupPreview.
    """
    settings = GroupSettings(seed_app_ids=(1, 2), required_tag_ids=(10,), max_games=50)
    matches = [
        Match(1, "Seed One", 80.0, True, (10,), {10: 300, 11: 100}, None),
        Match(2, "Seed Two", 75.5, True, (10,), {10: 200}, None),
        Match(3, "Similar", 66.6, False, (10,), {10: 50, 12: 40}, None),
    ]
    return GroupPreview(settings, {10: 1.0}, (10,), matches, candidates_checked=30)


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Cozy Farming", "cozy_farming"),
        ("  Roguelike / Deckbuilder!! ", "roguelike_deckbuilder"),
        ("Souls-like 2", "souls_like_2"),
    ],
)
def test_slugify(name, slug):
    assert groups.slugify(name) == slug


def test_slugify_needs_a_letter_or_number():
    with pytest.raises(ValueError, match="at least one letter or number"):
        groups.slugify("!!!")


def test_save_group_writes_everything():
    conn = RecordingConnection()
    tag_names = {10: "Roguelike", 11: "Card Game"}

    segment_id = groups.save_group(
        conn, slug="decks", name="Decks", preview=make_preview(), tag_names=tag_names
    )

    cur = conn.cur
    assert segment_id == 42
    assert statement(cur, "INSERT INTO segments") == ("decks", "Decks", None, 50, [10], [])
    assert statement(cur, "INSERT INTO tags") == [
        (10, "Roguelike"),
        (11, "Card Game"),
        (12, "Tag 12"),  # Not in tag_names, so it gets a placeholder name.
    ]
    assert statement(cur, "INSERT INTO games") == [(1, "Seed One"), (2, "Seed Two"), (3, "Similar")]
    assert statement(cur, "DELETE FROM game_tags") == ([1, 2, 3],)
    assert statement(cur, "INSERT INTO game_tags") == [
        (1, 10, 300, 1),
        (1, 11, 100, 2),
        (2, 10, 200, 1),
        (3, 10, 50, 1),
        (3, 12, 40, 2),
    ]
    assert statement(cur, "INSERT INTO segment_seeds") == [(42, 1), (42, 2)]
    assert statement(cur, "INSERT INTO game_segments") == [
        (1, 42, 80.0, True),
        (2, 42, 75.5, True),
        (3, 42, 66.6, False),
    ]


def test_save_group_only_deletes_rows_for_this_group():
    conn = RecordingConnection()
    groups.save_group(conn, slug="decks", name="Decks", preview=make_preview(), tag_names={})
    deletes = [(sql, params) for sql, params in conn.cur.statements if sql.startswith("DELETE")]
    assert all("WHERE" in sql for sql, _ in deletes)
    assert ("DELETE FROM segment_seeds WHERE segment_id = %s", (42,)) in deletes
    assert ("DELETE FROM game_segments WHERE segment_id = %s", (42,)) in deletes


def test_delete_group():
    conn = RecordingConnection()
    groups.delete_group(conn, 7)
    assert conn.cur.statements == [("DELETE FROM segments WHERE segment_id = %s", (7,))]


def test_list_groups_builds_groups():
    row = (5, "decks", "Decks", None, 100, [10], [66], [1, 2], ["Seed One", "Seed Two"], 40)
    (group,) = groups.list_groups(RecordingConnection(rows=[row]))
    assert group.slug == "decks"
    assert group.seed_app_ids == (1, 2)
    assert group.seed_names == ("Seed One", "Seed Two")
    assert group.game_count == 40
    assert group.settings() == GroupSettings((1, 2), (10,), (66,), 100)
