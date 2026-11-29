-- 009_add_snapshot_players_peak.sql
-- Why: the group page charts daily peak players. A single "playing right now" reading depends on
-- the time of day, so we also store SteamSpy's peak for the day before. Only adds a column.

BEGIN;

ALTER TABLE game_snapshots
    ADD COLUMN IF NOT EXISTS players_peak integer CHECK (players_peak >= 0);

COMMENT ON COLUMN game_snapshots.players_peak IS
    'Peak concurrent players on the day before snapshot_date (SteamSpy ccu).';

COMMIT;
