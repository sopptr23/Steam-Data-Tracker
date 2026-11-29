-- 006_add_group_seeds.sql
-- Why: groups (the segments table) are built in the Group Builder from 2-10 seed games; the
-- collector then adds the most similar games. Adds the seed list, group settings, and a
-- similarity score on each membership. Only adds columns/tables; nothing is removed.

BEGIN;

ALTER TABLE segments
    ADD COLUMN IF NOT EXISTS max_games        smallint    NOT NULL DEFAULT 100
        CHECK (max_games BETWEEN 1 AND 500),
    ADD COLUMN IF NOT EXISTS required_tag_ids integer[]   NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS excluded_tag_ids integer[]   NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS updated_at       timestamptz NOT NULL DEFAULT now();

COMMENT ON COLUMN segments.max_games IS 'Keep at most this many games in the group (seeds included).';
COMMENT ON COLUMN segments.required_tag_ids IS 'A game must have all of these tags to join the group.';
COMMENT ON COLUMN segments.excluded_tag_ids IS 'A game with any of these tags is kept out of the group.';

CREATE TABLE IF NOT EXISTS segment_seeds (
    segment_id  integer     NOT NULL REFERENCES segments (segment_id) ON DELETE CASCADE,
    app_id      integer     NOT NULL REFERENCES games (app_id) ON DELETE CASCADE,
    added_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (segment_id, app_id)
);

COMMENT ON TABLE segment_seeds IS
    'The games picked in the Group Builder to define each group (2-10 per group).';

ALTER TABLE game_segments
    ADD COLUMN IF NOT EXISTS similarity_pct numeric(5,2) CHECK (similarity_pct BETWEEN 0 AND 100),
    ADD COLUMN IF NOT EXISTS is_seed        boolean      NOT NULL DEFAULT false;

COMMENT ON COLUMN game_segments.similarity_pct IS
    'How closely the game''s tags match the group''s seed games, 0-100. Seeds score against the others.';
COMMENT ON COLUMN game_segments.is_seed IS 'True for the seed games that define the group.';

ALTER TABLE segment_seeds ENABLE ROW LEVEL SECURITY;

COMMIT;
