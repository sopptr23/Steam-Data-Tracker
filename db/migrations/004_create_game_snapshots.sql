-- 004_create_game_snapshots.sql
-- Why: the daily numbers per game (players, reviews, price, discount) that the dashboard trends.
-- The (app_id, snapshot_date) primary key makes a second run on the same day update, not duplicate.

BEGIN;

CREATE TABLE IF NOT EXISTS game_snapshots (
    app_id               integer     NOT NULL REFERENCES games (app_id) ON DELETE CASCADE,
    snapshot_date        date        NOT NULL,
    players_current      integer     CHECK (players_current >= 0),
    reviews_positive     integer     CHECK (reviews_positive >= 0),
    reviews_negative     integer     CHECK (reviews_negative >= 0),
    price_initial_cents  integer     CHECK (price_initial_cents >= 0),
    price_final_cents    integer     CHECK (price_final_cents >= 0),
    discount_pct         smallint    CHECK (discount_pct BETWEEN 0 AND 100),
    currency             char(3),
    captured_at          timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (app_id, snapshot_date)
);

-- Dashboard views filter and group by date across all games.
CREATE INDEX IF NOT EXISTS game_snapshots_snapshot_date_idx ON game_snapshots (snapshot_date);

COMMENT ON TABLE game_snapshots IS
    'One row per game per day (UTC). Metric columns are NULL when Steam did not return that number.';
COMMENT ON COLUMN game_snapshots.snapshot_date IS 'UTC calendar date the snapshot belongs to.';
COMMENT ON COLUMN game_snapshots.players_current IS 'Concurrent players at captured_at (GetNumberOfCurrentPlayers).';
COMMENT ON COLUMN game_snapshots.reviews_positive IS 'All-time positive review count at captured_at.';
COMMENT ON COLUMN game_snapshots.reviews_negative IS 'All-time negative review count at captured_at.';
COMMENT ON COLUMN game_snapshots.price_initial_cents IS 'List price before discount, in cents of currency. NULL for free or unpriced games.';
COMMENT ON COLUMN game_snapshots.price_final_cents IS 'Price actually charged after discount, in cents of currency.';
COMMENT ON COLUMN game_snapshots.discount_pct IS 'Store discount, 0-100.';
COMMENT ON COLUMN game_snapshots.currency IS 'ISO 4217 code of the price columns, e.g. USD.';
COMMENT ON COLUMN game_snapshots.captured_at IS 'When the collector fetched these numbers (last write wins within a day).';

ALTER TABLE game_snapshots ENABLE ROW LEVEL SECURITY;

COMMIT;
