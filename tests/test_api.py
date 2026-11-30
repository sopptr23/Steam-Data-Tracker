"""Tests for the web API, with Steam and the database swapped for fakes."""

import psycopg
import pytest
from fastapi.testclient import TestClient

from api import main
from collector import dashboard, db, similarity
from collector.http_client import HttpError
from collector.steam import Price, ReviewSummary, SearchHit, StoreItem


class FakeSteam:
    """A fake SteamClient with a small fixed catalog.

    Attributes:
        items: App ID to StoreItem.
        hits: What search_games() returns.
    """

    def __init__(self, items, hits=()):
        """Sets up the fake.

        Args:
            items: App ID to StoreItem.
            hits: Search results to return.
        """
        self.items = items
        self.hits = list(hits)

    def search_games(self, term, limit=10):
        """Returns the saved search results.

        Args:
            term: Ignored.
            limit: The most results to return.

        Returns:
            The search hits.
        """
        return self.hits[:limit]

    def get_store_items(self, app_ids):
        """Returns the known items for the given app IDs.

        Args:
            app_ids: Steam app IDs.

        Returns:
            App ID to StoreItem.
        """
        return {a: self.items[a] for a in app_ids if a in self.items}

    def get_tag_names(self):
        """Returns a couple of tag names.

        Returns:
            Tag ID to name.
        """
        return {1: "Card Game"}


class FakeConn:
    """A fake connection that only answers "does this slug exist" questions.

    Attributes:
        slugs: Saved group slugs and their segment IDs.
        saved: Whether a transaction was used.
    """

    def __init__(self, slugs=None):
        """Sets up the fake.

        Args:
            slugs: Slug to segment ID for groups that "exist".
        """
        self.slugs = dict(slugs or {})
        self.saved = False

    def execute(self, sql, params=None):
        """Answers slug lookups.

        Args:
            sql: The SQL.
            params: The parameters; the first one is the slug.

        Returns:
            Itself, so fetchone() works.
        """
        self._row = (self.slugs[params[0]],) if params and params[0] in self.slugs else None
        return self

    def fetchone(self):
        """Gets the row from the last lookup.

        Returns:
            The row, or None.
        """
        return self._row

    def transaction(self):
        """Pretends to start a transaction.

        Returns:
            A context manager that does nothing.
        """
        self.saved = True
        return _NullContext()


class _NullContext:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def item(app_id, name, item_type=0, pct=90, count=1000):
    """Makes a StoreItem for tests.

    Args:
        app_id: Steam app ID.
        name: Game name.
        item_type: Steam's app type number (0 is a full game).
        pct: Percent positive.
        count: Review count.

    Returns:
        The StoreItem.
    """
    return StoreItem(
        app_id, name, {1: 100}, ReviewSummary(count, pct, "Very Positive"), None, item_type
    )


class FakeRefresher:
    """A fake Refresher that writes down which groups it was asked to collect.

    Attributes:
        started: Slugs passed to refresh(), in order.
        statuses: Slug to the status status() should report.
    """

    def __init__(self):
        """Sets up the fake with nothing started."""
        self.started = []
        self.statuses = {}

    def mark_waiting(self, slug):
        """Notes the group as waiting.

        Args:
            slug: The group's key.
        """
        self.statuses[slug] = "waiting"

    def refresh(self, slug, steam, http):
        """Writes down the request instead of collecting.

        Args:
            slug: The group's key.
            steam: Ignored.
            http: Ignored.
        """
        self.started.append(slug)

    def status(self, slug):
        """Reports the saved status.

        Args:
            slug: The group's key.

        Returns:
            The status, or None.
        """
        return self.statuses.get(slug)


class FakeDailyJobs:
    """A fake DailyJobs that counts how often it was asked to start.

    Attributes:
        starts: How many times start_if_needed() was called.
    """

    def __init__(self):
        """Sets up the fake with nothing started."""
        self.starts = 0

    def start_if_needed(self, steam, http):
        """Counts the call instead of starting anything.

        Args:
            steam: Ignored.
            http: Ignored.

        Returns:
            False, since nothing really starts.
        """
        self.starts += 1
        return False

    def running(self):
        """Reports that nothing is running.

        Returns:
            False.
        """
        return False

    def status(self):
        """Reports one made-up step.

        Returns:
            A list with one status line.
        """
        return ["Reading followers: 3 of 10 games"]


@pytest.fixture
def client(monkeypatch):
    """Gives a test client whose Steam, database and background collecting are fakes.

    Yields:
        A (client, fake steam, fake connection) tuple.
    """
    steam = FakeSteam(
        {
            1: item(1, "Balatro"),
            2: item(2, "Balatro Soundtrack", item_type=11),
            3: item(3, "Slay the Spire"),
        },
        hits=[
            SearchHit(1, "Balatro", None, Price(1499, 1499, 0, "USD")),
            SearchHit(2, "Balatro Soundtrack", None, Price(299, 299, 0, "USD")),
        ],
    )
    conn = FakeConn({"decks": 7})
    main.app.dependency_overrides[main.get_steam] = lambda: steam
    main.app.dependency_overrides[main.get_conn] = lambda: conn
    main._tag_names = None
    monkeypatch.setattr(main, "refresher", FakeRefresher())
    monkeypatch.setattr(main, "daily_jobs", FakeDailyJobs())
    # Groups count as already collected today unless a test says otherwise.
    monkeypatch.setattr(main.store, "group_collected_today", lambda conn, slug: True)
    yield TestClient(main.app), steam, conn
    main.app.dependency_overrides.clear()


def test_search_keeps_full_games_with_price_and_rating(client):
    http, _, _ = client
    response = http.get("/api/search", params={"q": "balatro"})
    assert response.status_code == 200
    assert response.json() == [
        {
            "app_id": 1,
            "name": "Balatro",
            "price_cents": 1499,
            "discount_pct": 0,
            "currency": "USD",
            "rating_pct": 90,
            "review_count": 1000,
        }
    ]


def test_search_needs_a_query(client):
    http, _, _ = client
    assert http.get("/api/search", params={"q": ""}).status_code == 422


def test_games_returns_summaries_in_order(client):
    http, _, _ = client
    response = http.get("/api/games", params={"ids": "3,1,99"})
    assert [g["name"] for g in response.json()] == ["Slay the Spire", "Balatro"]


def test_games_rejects_bad_ids(client):
    http, _, _ = client
    assert http.get("/api/games", params={"ids": "1;DROP"}).status_code == 422


def test_list_groups(client, monkeypatch):
    http, _, _ = client
    card = dashboard.GroupCard("decks", "Decks", 100, ["Balatro"], ["Card Game"])
    monkeypatch.setattr(dashboard, "group_cards", lambda conn: [card])
    assert http.get("/api/groups").json() == [
        {
            "slug": "decks",
            "name": "Decks",
            "game_count": 100,
            "seed_names": ["Balatro"],
            "top_tags": ["Card Game"],
        }
    ]


@pytest.fixture
def fake_matching(monkeypatch):
    """Replaces matching and saving with fakes that remember what they were asked.

    Returns:
        A dict that collects the calls.
    """
    calls = {}

    def build_preview(steam, settings, names):
        calls["settings"] = settings
        return similarity.GroupPreview(settings, {}, (), [], 0)

    def save_group(conn, *, slug, name, preview, tag_names):
        calls["saved"] = (slug, name)

    monkeypatch.setattr(main.similarity, "build_preview", build_preview)
    monkeypatch.setattr(main.groups, "save_group", save_group)
    return calls


def test_create_group(client, fake_matching):
    http, _, conn = client
    response = http.post("/api/groups", json={"name": " Cozy Farming ", "seed_app_ids": [1, 3]})
    assert response.status_code == 201
    assert response.json() == {"slug": "cozy_farming"}
    assert fake_matching["saved"] == ("cozy_farming", "Cozy Farming")
    assert fake_matching["settings"].seed_app_ids == (1, 3)
    assert conn.saved
    assert main.refresher.started == ["cozy_farming"]  # Collecting starts right after saving.


def test_create_group_rejects_a_taken_name(client, fake_matching):
    http, _, _ = client
    response = http.post("/api/groups", json={"name": "Decks", "seed_app_ids": [1, 3]})
    assert response.status_code == 409
    assert "already a group" in response.json()["detail"]


def test_edit_group_keeps_its_slug(client, fake_matching):
    http, _, _ = client
    response = http.post(
        "/api/groups", json={"name": "New Name", "seed_app_ids": [1, 3], "slug": "decks"}
    )
    assert response.json() == {"slug": "decks"}
    assert fake_matching["saved"] == ("decks", "New Name")
    assert main.refresher.started == ["decks"]


def test_edit_missing_group_is_404(client, fake_matching):
    http, _, _ = client
    response = http.post("/api/groups", json={"name": "X", "seed_app_ids": [1, 3], "slug": "gone"})
    assert response.status_code == 404


@pytest.mark.parametrize("seeds", [[1], list(range(11))])
def test_create_group_needs_2_to_10_seeds(client, fake_matching, seeds):
    http, _, _ = client
    assert http.post("/api/groups", json={"name": "X", "seed_app_ids": seeds}).status_code == 422


def test_create_group_reports_matching_problems(client, monkeypatch):
    http, _, _ = client

    def no_tags(steam, settings, names):
        raise ValueError("Steam has no tag data for these seed games: [3].")

    monkeypatch.setattr(main.similarity, "build_preview", no_tags)
    response = http.post("/api/groups", json={"name": "X", "seed_app_ids": [1, 3]})
    assert response.status_code == 422
    assert "no tag data" in response.json()["detail"]


def test_group_page_404(client, monkeypatch):
    http, _, _ = client
    monkeypatch.setattr(dashboard, "group_page", lambda conn, slug: None)
    assert http.get("/api/groups/nope").status_code == 404


def _page():
    stats = dashboard.GroupStats(None, None, None, 1, 1, None, 0)
    row = dashboard.GameRow(1, "Balatro", True, 80.0, *[None] * 11)
    return dashboard.GroupPage("decks", "Decks", "2026-11-28", 100, [], [], [], stats, games=[row])


def test_opening_a_stale_group_starts_collecting(client, monkeypatch):
    http, _, _ = client
    monkeypatch.setattr(dashboard, "group_page", lambda conn, slug: _page())
    monkeypatch.setattr(main.store, "group_collected_today", lambda conn, slug: False)
    page = http.get("/api/groups/decks").json()
    assert page["refreshing"] == "waiting"
    assert main.refresher.started == ["decks"]
    http.get("/api/groups/decks")  # Already collecting, so it doesn't start a second time.
    assert main.refresher.started == ["decks"]


def test_opening_a_fresh_group_does_not_collect(client, monkeypatch):
    http, _, _ = client
    monkeypatch.setattr(dashboard, "group_page", lambda conn, slug: _page())
    assert http.get("/api/groups/decks").json()["refreshing"] is None
    assert main.refresher.started == []


def test_group_page_and_export(client, monkeypatch):
    http, _, _ = client
    monkeypatch.setattr(dashboard, "group_page", lambda conn, slug: _page())
    page = http.get("/api/groups/decks").json()
    assert page["name"] == "Decks"
    assert page["refreshing"] is None
    main.refresher.statuses["decks"] = "players"
    assert http.get("/api/groups/decks").json()["refreshing"] == "players"
    assert page["games"][0]["name"] == "Balatro"

    export = http.get("/api/groups/decks/export.csv")
    assert export.headers["content-type"].startswith("text/csv")
    assert 'filename="decks.csv"' in export.headers["content-disposition"]
    assert export.text.splitlines()[1].startswith("1,Balatro,True,80.0")


def test_delete_group(client, monkeypatch):
    http, _, conn = client
    deleted = []
    monkeypatch.setattr(
        main.groups, "delete_group", lambda c, segment_id: deleted.append(segment_id)
    )
    assert http.delete("/api/groups/decks").status_code == 204
    assert deleted == [7]
    assert http.delete("/api/groups/nope").status_code == 404


def test_steam_errors_become_502(client, monkeypatch):
    http, steam, _ = client

    def broken(term, limit=10):
        raise HttpError("store.steampowered.com/api/storesearch/ failed after 4 attempts", 503)

    monkeypatch.setattr(steam, "search_games", broken)
    response = http.get("/api/search", params={"q": "x"})
    assert response.status_code == 502
    assert "Steam didn't answer" in response.json()["detail"]


def test_database_errors_hide_the_password(client, monkeypatch):
    http, _, _ = client
    url = "postgresql://user:hunter2@db.example.com/postgres"
    monkeypatch.setattr(db, "database_url", lambda: url)

    def broken(conn):
        raise psycopg.OperationalError(f"could not connect with {url}")

    monkeypatch.setattr(dashboard, "group_cards", broken)
    response = TestClient(main.app, raise_server_exceptions=False).get("/api/groups")
    assert response.status_code == 500
    assert "hunter2" not in response.text


class FakeCheckRunner:
    """A fake CheckRunner that writes down which checks it was asked to run.

    Attributes:
        started: (check ID, target, same_price_band) for each run() call.
        statuses: Check ID to the status status() should report.
    """

    def __init__(self):
        """Sets up the fake with nothing started."""
        self.started = []
        self.statuses = {}

    def mark_waiting(self, check_id):
        """Notes the check as waiting.

        Args:
            check_id: The check's ID.
        """
        self.statuses[check_id] = "Waiting"

    def run(self, check_id, target, steam, tag_names, same_price_band=False, http=None):
        """Writes down the request instead of running it.

        Args:
            check_id: The check's ID.
            target: The game or idea.
            steam: Ignored.
            tag_names: Ignored.
            same_price_band: Whether to stick to the price band.
            http: Ignored.
        """
        self.started.append((check_id, target, same_price_band))

    def status(self, check_id):
        """Reports the saved status.

        Args:
            check_id: The check's ID.

        Returns:
            The status, or None.
        """
        return self.statuses.get(check_id)


@pytest.fixture
def fake_checks(monkeypatch):
    """Replaces the checks table and the check runner with fakes.

    Returns:
        A dict holding the saved checks ("rows") and what create_check() was asked ("created").
    """
    saved = {"rows": {}, "created": []}

    def create_check(conn, *, kind, name, app_id, inputs):
        saved["created"].append({"kind": kind, "name": name, "app_id": app_id, "inputs": inputs})
        return 42

    monkeypatch.setattr(main.checks, "create_check", create_check)
    monkeypatch.setattr(main.checks, "get_check", lambda conn, i: saved["rows"].get(i))
    monkeypatch.setattr(main.checks, "delete_check", lambda conn, i: saved["rows"].pop(i, 0) != 0)
    monkeypatch.setattr(main, "check_runner", FakeCheckRunner())
    return saved


def test_tags_are_sorted_by_name(client, monkeypatch):
    http, steam, _ = client
    monkeypatch.setattr(steam, "get_tag_names", lambda: {2: "roguelike", 1: "Card Game"})
    assert http.get("/api/tags").json() == [
        {"tag_id": 1, "name": "Card Game"},
        {"tag_id": 2, "name": "roguelike"},
    ]


def test_start_a_concept_check(client, fake_checks, monkeypatch):
    http, steam, _ = client
    monkeypatch.setattr(steam, "get_tag_names", lambda: {1: "Card Game", 2: "Roguelike"})
    body = {"tag_ids": [2, 1], "price_cents": 999, "release_month": "2027-03"}
    response = http.post("/api/checks", json={**body, "same_price_band": True})

    assert response.status_code == 201
    assert response.json() == {"check_id": 42}
    created = fake_checks["created"][-1]
    assert created["kind"] == "concept"
    assert created["name"] == "Roguelike, Card Game"  # No name typed, so the first tags.
    assert created["inputs"]["release_month"] == "2027-03"
    check_id, target, same_band = main.check_runner.started[-1]
    assert (check_id, target.price_cents, same_band) == (42, 999, True)
    assert main.check_runner.status(42) == "Waiting"


def test_concept_tags_must_be_different(client, fake_checks):
    http, _, _ = client
    assert http.post("/api/checks", json={"tag_ids": [1, 1]}).status_code == 422


def test_start_a_steam_game_check(client, fake_checks, monkeypatch):
    http, _, _ = client
    target = main.Target("Balatro", 1, {1: 1.0}, 1499, None)
    monkeypatch.setattr(main.comparables, "game_target", lambda steam, app_id, today: target)
    response = http.post("/api/checks", json={"app_id": 1})
    assert response.status_code == 201
    assert fake_checks["created"][-1]["kind"] == "steam_game"
    assert fake_checks["created"][-1]["app_id"] == 1
    assert main.check_runner.started[-1][1] is target


@pytest.mark.parametrize(
    "body",
    [
        {},  # Neither a game nor tags.
        {"app_id": 1, "tag_ids": [1, 2]},  # Both.
        {"tag_ids": [1, 999]},  # Not a Steam tag.
        {"tag_ids": [1, 2], "release_month": "2027-13"},
    ],
)
def test_bad_check_requests(client, fake_checks, body):
    http, _, _ = client
    assert http.post("/api/checks", json=body).status_code == 422
    assert fake_checks["created"] == []


def test_game_that_cant_be_compared_is_422(client, fake_checks, monkeypatch):
    http, _, _ = client

    def no_tags(steam, app_id, today):
        raise ValueError("Steam has no tag data for that game, so it can't be compared.")

    monkeypatch.setattr(main.comparables, "game_target", no_tags)
    response = http.post("/api/checks", json={"app_id": 1})
    assert response.status_code == 422
    assert "no tag data" in response.json()["detail"]


def test_get_check_shows_progress_while_running(client, fake_checks):
    http, _, _ = client
    fake_checks["rows"][7] = {"check_id": 7, "status": "running", "error": None}
    main.check_runner.statuses[7] = "Getting prices"
    assert http.get("/api/checks/7").json()["progress"] == "Getting prices"


def test_check_left_running_by_a_restart_shows_as_failed(client, fake_checks):
    http, _, _ = client
    fake_checks["rows"][7] = {"check_id": 7, "status": "running", "error": None}
    check = http.get("/api/checks/7").json()
    assert check["status"] == "failed"
    assert "restarted" in check["error"]


def test_get_and_delete_missing_check(client, fake_checks):
    http, _, _ = client
    assert http.get("/api/checks/5").status_code == 404
    assert http.delete("/api/checks/5").status_code == 404
    fake_checks["rows"][5] = {"check_id": 5, "status": "done"}
    assert http.delete("/api/checks/5").status_code == 204


def test_list_checks(client, monkeypatch):
    http, _, _ = client
    rows = [{"check_id": 1, "name": "Idea", "status": "done"}]
    monkeypatch.setattr(main.checks, "list_checks", lambda conn: rows)
    assert http.get("/api/checks").json() == rows


def test_check_actuals(client, fake_checks, monkeypatch):
    http, _, _ = client
    assert http.get("/api/checks/5/actuals").status_code == 404
    fake_checks["rows"][5] = {"check_id": 5, "app_id": None}
    assert http.get("/api/checks/5/actuals").json() == {"launch_date": None, "actuals": []}
    fake_checks["rows"][6] = {"check_id": 6, "app_id": 1}
    answer = {"launch_date": "2026-08-15", "actuals": []}
    monkeypatch.setattr(main.comparables, "actuals", lambda steam, app_id, today: answer)
    assert http.get("/api/checks/6/actuals").json() == answer


def test_opening_the_lists_starts_the_daily_jobs(client, fake_checks, monkeypatch):
    http, _, _ = client
    monkeypatch.setattr(main.dashboard, "group_cards", lambda conn: [])
    monkeypatch.setattr(main.checks, "list_checks", lambda conn: [])
    http.get("/api/groups")
    http.get("/api/checks")
    assert main.daily_jobs.starts == 2


def test_job_status(client, monkeypatch):
    http, _, _ = client
    monkeypatch.setattr(main.catalog, "count", lambda conn: 1234)
    monkeypatch.setattr(main.catalog, "is_ready", lambda conn: False)
    assert http.get("/api/jobs").json() == {
        "running": False,
        "steps": ["Reading followers: 3 of 10 games"],
        "catalog_games": 1234,
        "catalog_ready": False,
    }


def test_get_check_adds_the_newest_followers(client, fake_checks, monkeypatch):
    http, _, _ = client
    fake_checks["rows"][7] = {"check_id": 7, "status": "done", "error": None, "app_id": 5}
    monkeypatch.setattr(main.interest, "latest", lambda conn, app_id: {"followers": 9877})
    assert http.get("/api/checks/7").json()["attention"] == {"followers": 9877}
    estimates = http.get("/api/checks/7").json()["estimates"]
    assert [(e["basis"], e["mid"]) for e in estimates] == [("followers", 219)]  # 9,877 followers.
