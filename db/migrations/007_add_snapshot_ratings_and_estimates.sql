-- 007_add_snapshot_ratings_and_estimates.sql
-- Why: track the store rating (% positive and its label) and SteamSpy's owner and playtime
-- estimates per game per day. Only adds nullable columns.

BEGIN;

ALTER TABLE game_snapshots
    ADD COLUMN IF NOT EXISTS review_count            integer  CHECK (review_count >= 0),
    ADD COLUMN IF NOT EXISTS review_pct_positive     smallint CHECK (review_pct_positive BETWEEN 0 AND 100),
    ADD COLUMN IF NOT EXISTS review_score_label      text,
    ADD COLUMN IF NOT EXISTS owners_low              integer  CHECK (owners_low >= 0),
    ADD COLUMN IF NOT EXISTS owners_high             integer  CHECK (owners_high >= 0),
    ADD COLUMN IF NOT EXISTS playtime_avg_minutes    integer  CHECK (playtime_avg_minutes >= 0),
    ADD COLUMN IF NOT EXISTS playtime_median_minutes integer  CHECK (playtime_median_minutes >= 0);

COMMENT ON COLUMN game_snapshots.review_count IS
    'Review count behind the store score (Steam, off-topic review bombs excluded).';
COMMENT ON COLUMN game_snapshots.review_pct_positive IS 'Store rating: percent of reviews that are positive, 0-100.';
COMMENT ON COLUMN game_snapshots.review_score_label IS 'Store rating label, e.g. Very Positive, Mixed.';
COMMENT ON COLUMN game_snapshots.owners_low IS 'SteamSpy estimated owners, low end of the range.';
COMMENT ON COLUMN game_snapshots.owners_high IS 'SteamSpy estimated owners, high end of the range.';
COMMENT ON COLUMN game_snapshots.playtime_avg_minutes IS 'SteamSpy average all-time playtime per owner, minutes.';
COMMENT ON COLUMN game_snapshots.playtime_median_minutes IS 'SteamSpy median all-time playtime per owner, minutes.';
COMMENT ON COLUMN game_snapshots.reviews_positive IS 'All-time positive review count at captured_at (SteamSpy).';
COMMENT ON COLUMN game_snapshots.reviews_negative IS 'All-time negative review count at captured_at (SteamSpy).';

COMMIT;
