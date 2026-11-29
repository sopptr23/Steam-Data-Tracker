"""Runs the numbered SQL files in db/migrations/ and keeps track of which ones already ran.

Each file that runs gets saved in the ``schema_migrations`` table along with a checksum. If a
file that already ran gets edited, renamed, or deleted later, this stops and won't continue.
Make a new migration file instead.

Each migration file has its own ``BEGIN; ... COMMIT;``. A file only gets marked as done after it
commits, so if the program crashes right in between, the next run just runs that file again.
That's fine because the migrations are written to be safe to run twice (they use
``IF NOT EXISTS`` and ``ON CONFLICT DO NOTHING``).

Typical usage example:

  python -m collector.migrate            # Shows which migrations ran and which are left.
  python -m collector.migrate --apply    # Runs the ones that are left, in order.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from collector import db
from collector.db import redact

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "db" / "migrations"
FILENAME_PATTERN = re.compile(r"^(\d{3})_[a-z0-9]+(?:_[a-z0-9]+)*\.sql$")

_TRACKING_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    filename   text        PRIMARY KEY,
    checksum   text        NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE schema_migrations IS
    'Migration files from db/migrations/ already applied, written by collector.migrate.';
ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY;
"""


class MigrationError(Exception):
    """The migration files don't match what the database says already ran."""


@dataclass(frozen=True)
class Migration:
    """One SQL migration file.

    Attributes:
        number: The three-digit number at the start of the file name. Files run in this order.
        filename: The file name, like ``001_create_games.sql``.
        path: The full path to the file.
        checksum: A hash of the file's SQL, from checksum().
    """

    number: int
    filename: str
    path: Path
    checksum: str

    def read_sql(self) -> str:
        """Reads the SQL in the file.

        Returns:
            The file's text.
        """
        return self.path.read_text(encoding="utf-8")


def checksum(sql: str) -> str:
    """Makes a SHA-256 hash of a migration's SQL.

    Windows and Linux line endings give the same hash, so a file doesn't look "edited" just
    because git changed its line endings.

    Args:
        sql: The text of the migration file.

    Returns:
        The hash as a hex string.
    """
    normalized = sql.replace("\r\n", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def discover(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """Finds the migration files and puts them in order by number.

    Args:
        directory: The folder with the ``NNN_description.sql`` files.

    Returns:
        The migrations, sorted by number.

    Raises:
        MigrationError: If a ``.sql`` file has a bad name or two files have the same number.
    """
    migrations: dict[int, Migration] = {}
    for path in sorted(directory.glob("*.sql")):
        match = FILENAME_PATTERN.match(path.name)
        if not match:
            raise MigrationError(f"{path.name}: expected a name like 005_add_something.sql")
        number = int(match.group(1))
        if number in migrations:
            raise MigrationError(
                f"{path.name} and {migrations[number].filename} share number {number:03d}"
            )
        text = path.read_text(encoding="utf-8")
        migrations[number] = Migration(number, path.name, path, checksum(text))
    return [migrations[n] for n in sorted(migrations)]


def plan(migrations: list[Migration], applied: dict[str, str]) -> list[Migration]:
    """Figures out which migrations still need to run, and checks nothing old was changed.

    Args:
        migrations: All the migration files, in order.
        applied: File name to checksum, for every migration the database already ran.

    Returns:
        The migrations that still need to run, in the order to run them.

    Raises:
        MigrationError: If a file that already ran was edited or deleted, or a new file has a
            lower number than one that already ran.
    """
    by_name = {m.filename: m for m in migrations}
    for filename, recorded in sorted(applied.items()):
        if filename not in by_name:
            raise MigrationError(f"{filename} was applied but the file is missing")
        if by_name[filename].checksum != recorded:
            raise MigrationError(
                f"{filename} was edited after it was applied; put the change in a new migration"
            )

    pending = [m for m in migrations if m.filename not in applied]
    highest_applied = max((by_name[f].number for f in applied), default=0)
    out_of_order = [m.filename for m in pending if m.number < highest_applied]
    if out_of_order:
        raise MigrationError(
            f"{', '.join(out_of_order)} would run after a higher-numbered migration; renumber them"
        )
    return pending


def connect(database_url: str) -> psycopg.Connection:
    """Connects to the database in autocommit mode.

    Autocommit means each migration file handles its own transaction with BEGIN and COMMIT.

    Args:
        database_url: The Postgres connection string.

    Returns:
        The open connection.

    Raises:
        psycopg.Error: If it couldn't connect.
    """
    return db.connect(database_url, autocommit=True)


def fetch_applied(conn: psycopg.Connection) -> dict[str, str]:
    """Reads which migrations already ran. This doesn't change anything in the database.

    Args:
        conn: An open database connection.

    Returns:
        File name to checksum for every migration that ran. Empty if the tracking table
        doesn't exist yet.

    Raises:
        psycopg.Error: If a query failed.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
        row = cur.fetchone()
        if not row or not row[0]:
            return {}
        cur.execute("SELECT filename, checksum FROM schema_migrations")
        return {filename: digest for filename, digest in cur.fetchall()}


def apply(conn: psycopg.Connection, migrations: list[Migration]) -> None:
    """Runs migrations in order, marking each one as done after it commits.

    Args:
        conn: An open autocommit database connection.
        migrations: The migrations that still need to run, from plan().

    Raises:
        psycopg.Error: If a migration failed. The ones before it stay applied and marked done.
    """
    with conn.cursor() as cur:
        cur.execute(_TRACKING_TABLE_SQL)
        for migration in migrations:
            logger.info("Applying %s", migration.filename)
            cur.execute(migration.read_sql())
            cur.execute(
                "INSERT INTO schema_migrations (filename, checksum) VALUES (%s, %s)",
                (migration.filename, migration.checksum),
            )


def _report(migrations: list[Migration], pending: list[Migration]) -> None:
    """Logs whether each migration already ran or is still waiting.

    Args:
        migrations: All the migration files, in order.
        pending: The ones that haven't run yet.
    """
    pending_names = {m.filename for m in pending}
    for migration in migrations:
        state = "pending" if migration.filename in pending_names else "applied"
        logger.info("%-8s %s", state, migration.filename)
    if pending:
        logger.info("%d pending. Run with --apply to apply them.", len(pending))
    else:
        logger.info("Database is up to date.")


def run(database_url: str, *, do_apply: bool, directory: Path = MIGRATIONS_DIR) -> int:
    """Shows which migrations are waiting, and runs them if asked to.

    Errors get logged (with secrets hidden) instead of being raised.

    Args:
        database_url: The Postgres connection string.
        do_apply: Whether to actually run the waiting migrations. If False, it only reports.
        directory: The folder with the migration files.

    Returns:
        Exit code: 0 if it worked, 1 if something failed.
    """
    try:
        migrations = discover(directory)
        with connect(database_url) as conn:
            pending = plan(migrations, fetch_applied(conn))
            if do_apply and pending:
                apply(conn, pending)
                logger.info("Applied %d migration(s).", len(pending))
                pending = []
            _report(migrations, pending)
    except MigrationError as exc:
        logger.error("Migration check failed: %s", exc)
        return 1
    except psycopg.Error as exc:
        logger.error("Database error: %s", redact(str(exc), database_url))
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    """Runs the migration tool from the command line.

    Args:
        argv: Command-line arguments. Uses ``sys.argv[1:]`` if not given.

    Returns:
        Exit code: 0 if it worked, 1 if something failed, 2 if DATABASE_URL isn't set.
    """
    parser = argparse.ArgumentParser(prog="python -m collector.migrate", description=__doc__)
    parser.add_argument("--apply", action="store_true", help="apply pending migrations")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    load_dotenv()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        logger.error("DATABASE_URL is not set. Add it to .env (see env.example).")
        return 2
    return run(database_url, do_apply=args.apply)


if __name__ == "__main__":
    sys.exit(main())
