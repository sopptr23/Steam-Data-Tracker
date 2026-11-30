-- 012_create_checks.sql
-- Why: saves each "check" (a Steam game or a game idea compared with similar past games), so
-- it can be opened again later and compared with how the game actually did. Only adds a table.

BEGIN;

CREATE TABLE IF NOT EXISTS checks (
    check_id     bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind         text        NOT NULL CHECK (kind IN ('steam_game', 'concept')),
    name         text        NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    app_id       integer     CHECK (app_id > 0),
    inputs       jsonb       NOT NULL,
    status       text        NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'done', 'failed')),
    result       jsonb,
    error        text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    CHECK ((kind = 'steam_game') = (app_id IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS checks_created_at_idx ON checks (created_at DESC);

COMMENT ON TABLE checks IS
    'One row per check: a Steam game or a game idea compared with similar past games by first-year reviews.';
COMMENT ON COLUMN checks.kind IS 'steam_game (an app on Steam, released or not) or concept (tags and price typed in).';
COMMENT ON COLUMN checks.inputs IS 'What the check was asked: tag IDs, price in cents, planned release month, filters.';
COMMENT ON COLUMN checks.result IS 'The finished comparison as JSON (summary, pace, comparable games). NULL until done.';
COMMENT ON COLUMN checks.error IS 'Why the check failed, when status is failed. Never holds credentials.';

ALTER TABLE checks ENABLE ROW LEVEL SECURITY;

COMMIT;
