-- 010_update_players_peak_comment.sql
-- Why: players_peak now holds the peak for snapshot_date itself (SteamCharts daily peaks,
-- with SteamSpy as a fallback), not the day before. Only the column's description changes.

BEGIN;

COMMENT ON COLUMN game_snapshots.players_peak IS
    'Most players at once during snapshot_date (UTC). From SteamCharts hourly counts, or SteamSpy if SteamCharts lacks the game.';

COMMIT;
