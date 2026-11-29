-- 003_create_game_segments.sql
-- Why: which segments each game belongs to. A game can be in several segments, or none.

BEGIN;

CREATE TABLE IF NOT EXISTS game_segments (
    app_id         integer     NOT NULL REFERENCES games (app_id) ON DELETE CASCADE,
    segment_id     integer     NOT NULL REFERENCES segments (segment_id) ON DELETE CASCADE,
    classified_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (app_id, segment_id)
);

-- The primary key covers lookups by app_id; dashboard views join from the segment side.
CREATE INDEX IF NOT EXISTS game_segments_segment_id_idx ON game_segments (segment_id);

COMMENT ON TABLE game_segments IS
    'One row per (game, segment) membership, written by the collector''s classifier.';
COMMENT ON COLUMN game_segments.classified_at IS 'When the classifier last put this game in this segment.';

ALTER TABLE game_segments ENABLE ROW LEVEL SECURITY;

COMMIT;
