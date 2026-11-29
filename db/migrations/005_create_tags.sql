-- 005_create_tags.sql
-- Why: Steam user tags (with how strongly players voted for them) drive group similarity and
-- show what players think defines each game.

BEGIN;

CREATE TABLE IF NOT EXISTS tags (
    tag_id      integer     PRIMARY KEY,
    name        text        NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE tags IS 'Steam user tag names, one row per tag (IStoreService/GetTagList).';

CREATE TABLE IF NOT EXISTS game_tags (
    app_id      integer     NOT NULL REFERENCES games (app_id) ON DELETE CASCADE,
    tag_id      integer     NOT NULL REFERENCES tags (tag_id),
    weight      integer     NOT NULL CHECK (weight >= 0),
    tag_rank    smallint    NOT NULL CHECK (tag_rank >= 1),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (app_id, tag_id)
);

CREATE INDEX IF NOT EXISTS game_tags_tag_id_idx ON game_tags (tag_id);

COMMENT ON TABLE game_tags IS
    'Current top user tags per game (up to 20), refreshed by the collector. One row per (game, tag).';
COMMENT ON COLUMN game_tags.weight IS
    'Steam''s tag weight: relative strength of player votes for this tag on this game.';
COMMENT ON COLUMN game_tags.tag_rank IS '1 = the tag players voted for most on this game.';

ALTER TABLE tags ENABLE ROW LEVEL SECURITY;
ALTER TABLE game_tags ENABLE ROW LEVEL SECURITY;

COMMIT;
