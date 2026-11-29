"""Tests for the migration runner. These don't use a real database, just a fake one."""

from pathlib import Path

import pytest

from collector import migrate
from collector.migrate import Migration, MigrationError


def write(directory: Path, name: str, sql: str = "BEGIN;\nSELECT 1;\nCOMMIT;\n") -> None:
    """Writes a migration file without changing its line endings.

    Args:
        directory: Folder to write into.
        name: File name, e.g. "001_a.sql".
        sql: File contents.
    """
    (directory / name).write_text(sql, encoding="utf-8", newline="")


def make(tmp_path: Path, *names: str) -> list[Migration]:
    """Writes some simple migration files and then finds them with discover().

    Args:
        tmp_path: Folder to write into.
        *names: File names to make. Each one just has BEGIN, a SELECT, and COMMIT.

    Returns:
        The migrations that were found, in order by number.
    """
    for name in names:
        write(tmp_path, name)
    return migrate.discover(tmp_path)


def test_discover_sorts_by_number(tmp_path):
    migrations = make(tmp_path, "010_later.sql", "002_second.sql", "001_first.sql")
    assert [m.filename for m in migrations] == [
        "001_first.sql",
        "002_second.sql",
        "010_later.sql",
    ]
    assert [m.number for m in migrations] == [1, 2, 10]


def test_discover_ignores_non_sql_files(tmp_path):
    (tmp_path / "README.md").write_text("notes")
    assert [m.filename for m in make(tmp_path, "001_first.sql")] == ["001_first.sql"]


@pytest.mark.parametrize(
    "bad_name", ["1_short.sql", "001-dash.sql", "001_Upper.sql", "001_.sql", "abc_name.sql"]
)
def test_discover_rejects_misnamed_files(tmp_path, bad_name):
    write(tmp_path, bad_name)
    with pytest.raises(MigrationError, match="expected a name like"):
        migrate.discover(tmp_path)


def test_discover_rejects_duplicate_numbers(tmp_path):
    with pytest.raises(MigrationError, match="share number 002"):
        make(tmp_path, "002_a.sql", "002_b.sql")


def test_checksum_ignores_line_endings():
    assert migrate.checksum("BEGIN;\r\nCOMMIT;\r\n") == migrate.checksum("BEGIN;\nCOMMIT;\n")


def test_checksum_changes_when_sql_changes():
    assert migrate.checksum("SELECT 1;") != migrate.checksum("SELECT 2;")


def test_plan_everything_pending_on_empty_database(tmp_path):
    migrations = make(tmp_path, "001_a.sql", "002_b.sql")
    assert migrate.plan(migrations, {}) == migrations


def test_plan_skips_applied(tmp_path):
    first, second = make(tmp_path, "001_a.sql", "002_b.sql")
    assert migrate.plan([first, second], {first.filename: first.checksum}) == [second]


def test_plan_nothing_pending_when_all_applied(tmp_path):
    migrations = make(tmp_path, "001_a.sql")
    applied = {m.filename: m.checksum for m in migrations}
    assert migrate.plan(migrations, applied) == []


def test_plan_rejects_edited_applied_file(tmp_path):
    migrations = make(tmp_path, "001_a.sql")
    with pytest.raises(MigrationError, match="edited after it was applied"):
        migrate.plan(migrations, {"001_a.sql": "old-checksum"})


def test_plan_rejects_missing_applied_file(tmp_path):
    migrations = make(tmp_path, "001_a.sql")
    applied = {"001_a.sql": migrations[0].checksum, "002_gone.sql": "x"}
    with pytest.raises(MigrationError, match="002_gone.sql was applied but the file is missing"):
        migrate.plan(migrations, applied)


def test_plan_rejects_pending_file_below_applied_number(tmp_path):
    first, second, third = make(tmp_path, "001_a.sql", "002_b.sql", "003_c.sql")
    applied = {first.filename: first.checksum, third.filename: third.checksum}
    with pytest.raises(MigrationError, match="002_b.sql would run after"):
        migrate.plan([first, second, third], applied)


def test_redact_hides_url_and_password():
    url = "postgresql://user:s3cret-pw@db.example.com:5432/postgres"
    message = f"failed for {url} and again s3cret-pw"
    redacted = migrate.redact(message, url)
    assert "s3cret-pw" not in redacted
    assert url not in redacted


def test_redact_without_password_leaves_message():
    assert migrate.redact("timeout", "postgresql://db.example.com/postgres") == "timeout"


class FakeCursor:
    """A fake psycopg cursor that only knows the queries the migration runner uses.

    Attributes:
        conn: The FakeConnection this cursor came from.
    """

    def __init__(self, conn):
        """Sets up the cursor.

        Args:
            conn: The FakeConnection that holds the fake database.
        """
        self.conn = conn
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        """Saves the SQL and updates the fake database to match.

        Args:
            sql: The SQL text.
            params: The query parameters, if there are any.
        """
        self.conn.executed.append((sql, params))
        if "to_regclass" in sql:
            self._rows = [(self.conn.tracking_exists,)]
        elif sql.startswith("SELECT filename"):
            self._rows = list(self.conn.applied.items())
        elif sql.startswith("INSERT INTO schema_migrations"):
            self.conn.applied[params[0]] = params[1]

    def fetchone(self):
        """Gets the first row from the last query.

        Returns:
            The first row, or None if there aren't any rows.
        """
        return self._rows[0] if self._rows else None

    def fetchall(self):
        """Gets all the rows from the last query.

        Returns:
            The rows.
        """
        return self._rows


class FakeConnection:
    """A fake psycopg connection that also holds the fake database.

    Attributes:
        applied: File name to checksum, like the schema_migrations table would have.
        tracking_exists: Whether the schema_migrations table exists yet.
        executed: Every SQL statement run so far, as (sql, params) pairs.
    """

    def __init__(self, applied=None):
        """Sets up the connection.

        Args:
            applied: Migrations that already ran. If this is given, the tracking table counts
                as already existing.
        """
        self.applied = dict(applied or {})
        self.tracking_exists = bool(applied)
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        """Makes a cursor for the fake database.

        Returns:
            A FakeCursor.
        """
        return FakeCursor(self)


@pytest.fixture
def fake_db(monkeypatch):
    """Makes migrate.connect() hand back a new, empty fake database.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The FakeConnection that the runner will use.
    """
    conn = FakeConnection()
    monkeypatch.setattr(migrate, "connect", lambda url: conn)
    return conn


def executed_sql(conn):
    """Gets the SQL of every statement that ran on a fake connection.

    Args:
        conn: The FakeConnection.

    Returns:
        The SQL strings, in the order they ran.
    """
    return [sql for sql, _ in conn.executed]


def test_run_status_only_does_not_write(tmp_path, fake_db):
    make(tmp_path, "001_a.sql")
    assert migrate.run("postgresql://x", do_apply=False, directory=tmp_path) == 0
    assert all(sql.lstrip().startswith("SELECT") for sql in executed_sql(fake_db))
    assert fake_db.applied == {}


def test_run_apply_applies_in_order_and_records(tmp_path, fake_db):
    write(tmp_path, "002_b.sql", "-- b\n")
    write(tmp_path, "001_a.sql", "-- a\n")
    assert migrate.run("postgresql://x", do_apply=True, directory=tmp_path) == 0
    sql = executed_sql(fake_db)
    assert sql.index("-- a\n") < sql.index("-- b\n")
    assert list(fake_db.applied) == ["001_a.sql", "002_b.sql"]


def test_run_apply_twice_is_a_no_op(tmp_path, fake_db):
    make(tmp_path, "001_a.sql")
    migrate.run("postgresql://x", do_apply=True, directory=tmp_path)
    fake_db.tracking_exists = True
    fake_db.executed.clear()
    assert migrate.run("postgresql://x", do_apply=True, directory=tmp_path) == 0
    assert all(sql.lstrip().startswith("SELECT") for sql in executed_sql(fake_db))


def test_run_returns_1_on_edited_migration(tmp_path, monkeypatch):
    make(tmp_path, "001_a.sql")
    conn = FakeConnection(applied={"001_a.sql": "stale"})
    monkeypatch.setattr(migrate, "connect", lambda url: conn)
    assert migrate.run("postgresql://x", do_apply=True, directory=tmp_path) == 1


def test_run_redacts_database_errors(tmp_path, monkeypatch, caplog):
    url = "postgresql://user:hunter2@db.example.com/postgres"

    def fail(_url):
        """Pretends the connection failed, with the password inside the error message.

        Args:
            _url: Ignored.

        Raises:
            psycopg.OperationalError: Always.
        """
        raise migrate.psycopg.OperationalError(f"could not connect using {url}")

    monkeypatch.setattr(migrate, "connect", fail)
    make(tmp_path, "001_a.sql")
    assert migrate.run(url, do_apply=False, directory=tmp_path) == 1
    assert "hunter2" not in caplog.text
    assert "Database error" in caplog.text


def test_main_without_database_url_exits_2(monkeypatch):
    monkeypatch.setattr(migrate, "load_dotenv", lambda: None)  # Never load the real .env.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert migrate.main([]) == 2
