"""Checks the real files in db/migrations/: names, numbers, transactions, and no risky SQL."""

import re

import pytest

from collector import migrate

MIGRATIONS = migrate.discover()

DESTRUCTIVE = re.compile(r"\b(DROP|TRUNCATE)\b|\bDELETE\s+FROM\s+\w+\s*;", re.IGNORECASE)


def strip_comments(sql: str) -> str:
    """Removes ``--`` comments from SQL, so words in comments don't trip the checks.

    Args:
        sql: The SQL text.

    Returns:
        The SQL without its comments.
    """
    return re.sub(r"--[^\n]*", "", sql)


def test_there_are_migrations():
    assert MIGRATIONS


def test_numbers_are_contiguous_from_one():
    assert [m.number for m in MIGRATIONS] == list(range(1, len(MIGRATIONS) + 1))


@pytest.mark.parametrize("migration", MIGRATIONS, ids=lambda m: m.filename)
def test_wrapped_in_a_transaction(migration):
    body = strip_comments(migration.read_sql()).strip()
    assert body.upper().startswith("BEGIN;")
    assert body.upper().endswith("COMMIT;")


@pytest.mark.parametrize("migration", MIGRATIONS, ids=lambda m: m.filename)
def test_no_destructive_statements(migration):
    # DROP / TRUNCATE / unfiltered DELETE need the user's explicit OK (see CLAUDE.md).
    # If one was approved, allow-list that file here with a comment saying who approved it.
    assert not DESTRUCTIVE.search(strip_comments(migration.read_sql()))


@pytest.mark.parametrize("migration", MIGRATIONS, ids=lambda m: m.filename)
def test_new_tables_enable_row_level_security(migration):
    sql = strip_comments(migration.read_sql())
    for table in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", sql, re.IGNORECASE):
        assert re.search(rf"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY", sql), table
