-- 013_create_catalog_followers_wishlist.sql
-- Why: three new kinds of data.
--   1. catalog_games: every Steam game launched in the last 6 years (plus upcoming ones) with its
--      tags, so checks can match against all of them instead of a sample of store search pages.
--   2. follower_snapshots: each game's public follower count per day. Steam doesn't publish
--      wishlists; followers move closely with them, and recording them before launch is the only
--      way to learn later how pre-launch interest relates to how a game did.
--   3. wishlist_ranks: each upcoming game's position in Steam's most-wishlisted list per day.
-- Plus job_runs, which remembers what the daily background jobs have done so they run once per
-- day and pick up where they left off. Only adds tables.

BEGIN;

CREATE TABLE IF NOT EXISTS catalog_games (
    app_id        integer     PRIMARY KEY CHECK (app_id > 0),
    name          text        NOT NULL,
    launch_date   date,
    coming_soon   boolean     NOT NULL DEFAULT false,
    tag_ids       integer[]   NOT NULL DEFAULT '{}',
    tag_weights   integer[]   NOT NULL DEFAULT '{}',
    review_count  integer     CHECK (review_count >= 0),
    rating_pct    smallint    CHECK (rating_pct BETWEEN 0 AND 100),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CHECK (cardinality(tag_ids) = cardinality(tag_weights))
);

-- Checks look up games that launched in a date range and share at least one tag.
CREATE INDEX IF NOT EXISTS catalog_games_launch_date_idx ON catalog_games (launch_date);
CREATE INDEX IF NOT EXISTS catalog_games_tag_ids_idx ON catalog_games USING gin (tag_ids);

COMMENT ON TABLE catalog_games IS
    'Every Steam game launched in the last 6 years, plus upcoming ones, with tags. Checks match against it. Separate from games, which holds tracked games.';
COMMENT ON COLUMN catalog_games.launch_date IS 'First day it could be bought and reviewed (Early Access counts). NULL if not out.';
COMMENT ON COLUMN catalog_games.tag_ids IS 'Steam user tag IDs, strongest first. tag_weights holds the votes for each, in the same order.';
COMMENT ON COLUMN catalog_games.review_count IS 'All-time reviews (all languages) when the row was last updated.';

CREATE TABLE IF NOT EXISTS follower_snapshots (
    app_id         integer NOT NULL CHECK (app_id > 0),
    snapshot_date  date    NOT NULL,
    followers      integer NOT NULL CHECK (followers >= 0),
    PRIMARY KEY (app_id, snapshot_date)
);

COMMENT ON TABLE follower_snapshots IS
    'Public Steam follower count per game per day (UTC). Daily for tracked, checked and top-wishlisted games; weekly for other upcoming games.';

CREATE TABLE IF NOT EXISTS wishlist_ranks (
    app_id         integer NOT NULL CHECK (app_id > 0),
    snapshot_date  date    NOT NULL,
    rank           integer NOT NULL CHECK (rank >= 1),
    out_of         integer NOT NULL CHECK (out_of >= rank),
    PRIMARY KEY (app_id, snapshot_date)
);

CREATE INDEX IF NOT EXISTS wishlist_ranks_snapshot_date_idx ON wishlist_ranks (snapshot_date);

COMMENT ON TABLE wishlist_ranks IS
    'Position in the Steam store''s most-wishlisted list of upcoming games, per day. 1 is the most wishlisted.';
COMMENT ON COLUMN wishlist_ranks.out_of IS 'How many upcoming games the list had that day.';

CREATE TABLE IF NOT EXISTS job_runs (
    job           text        PRIMARY KEY,
    last_run_on   date,
    cursor        integer     NOT NULL DEFAULT 0,
    finished      boolean     NOT NULL DEFAULT false,
    updated_at    timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE job_runs IS
    'What each daily background job has done: the last day it finished, and how far a long job (like the first catalog crawl) got.';
COMMENT ON COLUMN job_runs.cursor IS 'Where a long job should pick up next time, like a store search position.';

ALTER TABLE catalog_games ENABLE ROW LEVEL SECURITY;
ALTER TABLE follower_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE wishlist_ranks ENABLE ROW LEVEL SECURITY;
ALTER TABLE job_runs ENABLE ROW LEVEL SECURITY;

COMMIT;
