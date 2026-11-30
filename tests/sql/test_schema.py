"""Tests the tables on a throwaway Postgres database from TEST_DATABASE_URL.

Never point TEST_DATABASE_URL at the real database. These tests are skipped if it isn't set.
"""

import os
from datetime import date

import pytest

from collector import checks, migrate, outcomes
from collector.outcomes import Outcome

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture(scope="module")
def migrated():
    """Runs all the migrations on the test database, once for this file."""
    assert migrate.run(TEST_DATABASE_URL, do_apply=True) == 0


@pytest.fixture
def cur(migrated):
    """Gives the test a cursor. Everything the test does gets rolled back after.

    Args:
        migrated: Makes sure the migrations ran first.

    Yields:
        A psycopg cursor for the test database.
    """
    psycopg = migrate.psycopg
    with psycopg.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cursor:
        yield cursor
        conn.rollback()


def test_second_apply_has_nothing_pending(migrated):
    with migrate.connect(TEST_DATABASE_URL) as conn:
        assert migrate.plan(migrate.discover(), migrate.fetch_applied(conn)) == []


def test_snapshot_upsert_keeps_one_row_per_game_per_day(cur):
    cur.execute("INSERT INTO games (app_id, name) VALUES (%s, %s)", (999_000_001, "Test Game"))
    upsert = """
        INSERT INTO game_snapshots (app_id, snapshot_date, players_current)
        VALUES (%s, %s, %s)
        ON CONFLICT (app_id, snapshot_date) DO UPDATE SET players_current = EXCLUDED.players_current
    """
    cur.execute(upsert, (999_000_001, "2026-11-28", 100))
    cur.execute(upsert, (999_000_001, "2026-11-28", 150))
    cur.execute("SELECT players_current FROM game_snapshots WHERE app_id = %s", (999_000_001,))
    assert cur.fetchall() == [(150,)]


def test_game_can_be_in_two_segments(cur):
    cur.execute("INSERT INTO games (app_id, name) VALUES (%s, %s)", (999_000_002, "Hybrid"))
    cur.execute(
        "INSERT INTO segments (slug, name) VALUES ('test_a', 'A'), ('test_b', 'B') "
        "RETURNING segment_id"
    )
    segment_ids = [row[0] for row in cur.fetchall()]
    for segment_id in segment_ids:
        cur.execute(
            "INSERT INTO game_segments (app_id, segment_id) VALUES (%s, %s)",
            (999_000_002, segment_id),
        )
    cur.execute("SELECT count(*) FROM game_segments WHERE app_id = %s", (999_000_002,))
    assert cur.fetchone() == (2,)


@pytest.mark.parametrize("bad_slug", ["Has Caps", "trailing_", "dash-slug", ""])
def test_segment_slug_must_be_snake_case(cur, bad_slug):
    with pytest.raises(migrate.psycopg.errors.CheckViolation):
        cur.execute("INSERT INTO segments (slug, name) VALUES (%s, 'x')", (bad_slug,))


def test_game_tags_and_seeds(cur):
    cur.execute("INSERT INTO games (app_id, name) VALUES (%s, %s)", (999_000_004, "Tagged"))
    cur.execute("INSERT INTO tags (tag_id, name) VALUES (%s, %s)", (999_001, "Test Tag"))
    cur.execute(
        "INSERT INTO game_tags (app_id, tag_id, weight, tag_rank) VALUES (%s, %s, %s, %s)",
        (999_000_004, 999_001, 500, 1),
    )
    cur.execute(
        "INSERT INTO segments (slug, name) VALUES ('test_seeded', 'S') RETURNING segment_id"
    )
    (segment_id,) = cur.fetchone()
    cur.execute(
        "INSERT INTO segment_seeds (segment_id, app_id) VALUES (%s, %s)", (segment_id, 999_000_004)
    )
    cur.execute("SELECT max_games FROM segments WHERE segment_id = %s", (segment_id,))
    assert cur.fetchone() == (100,)


def test_review_key_must_be_sha256_hex(cur):
    cur.execute("INSERT INTO games (app_id, name) VALUES (%s, %s)", (999_000_005, "Reviewed"))
    with pytest.raises(migrate.psycopg.errors.CheckViolation):
        cur.execute(
            "INSERT INTO reviews (review_key, app_id, recommended, review_text) "
            "VALUES (%s, %s, %s, %s)",
            ("https://steamcommunity.com/id/someone", 999_000_005, True, "ok"),
        )


def test_discount_must_be_0_to_100(cur):
    cur.execute("INSERT INTO games (app_id, name) VALUES (%s, %s)", (999_000_003, "Sale"))
    with pytest.raises(migrate.psycopg.errors.CheckViolation):
        cur.execute(
            "INSERT INTO game_snapshots (app_id, snapshot_date, discount_pct) VALUES (%s, %s, %s)",
            (999_000_003, "2026-11-28", 101),
        )


def test_launch_outcomes_round_trip(cur):
    first = Outcome(date(2024, 3, 5), tuple(range(1, 13)))
    outcomes.save_outcome(cur, 999_000_010, first)
    outcomes.save_outcome(cur, 999_000_010, Outcome(date(2024, 3, 5), (7,) * 12))  # Replaces.
    assert outcomes.load_outcomes(cur, [999_000_010, 999_000_011]) == {
        999_000_010: Outcome(date(2024, 3, 5), (7,) * 12)
    }


def test_launch_outcomes_need_12_months(cur):
    with pytest.raises(migrate.psycopg.errors.CheckViolation):
        cur.execute(
            "INSERT INTO launch_outcomes (app_id, launch_date, reviews_by_month) "
            "VALUES (%s, %s, %s)",
            (999_000_012, "2024-01-01", [1, 2, 3]),
        )


def test_checks_lifecycle(cur):
    check_id = checks.create_check(
        cur, kind="concept", name="Idea", app_id=None, inputs={"tag_ids": [1, 2]}
    )
    assert checks.get_check(cur, check_id)["status"] == "running"
    result = {"summary": {"median": 120.0, "count": 40, "share_over": [[100, 0.5], [1000, 0.25]]}}
    checks.finish_check(cur, check_id, result)

    check = checks.get_check(cur, check_id)
    assert (check["status"], check["result"], check["inputs"]) == (
        "done",
        result,
        {"tag_ids": [1, 2]},
    )
    listed = next(c for c in checks.list_checks(cur) if c["check_id"] == check_id)
    assert (listed["median"], listed["count"], listed["share_over_1000"]) == (120.0, 40, 0.25)

    checks.fail_check(cur, check_id, "Steam didn't answer")
    assert checks.get_check(cur, check_id)["error"] == "Steam didn't answer"
    assert checks.delete_check(cur, check_id) is True
    assert checks.get_check(cur, check_id) is None


@pytest.mark.parametrize(
    ("kind", "app_id"), [("steam_game", None), ("concept", 5), ("other", None)]
)
def test_check_kind_matches_app_id(cur, kind, app_id):
    with pytest.raises(migrate.psycopg.errors.CheckViolation):
        checks.create_check(cur, kind=kind, name="x", app_id=app_id, inputs={})
