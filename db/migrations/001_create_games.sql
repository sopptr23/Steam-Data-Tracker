-- 001_create_games.sql
-- Why: one row per tracked Steam app, holding the slow-changing store details
-- (name, genres, tags, release date) that segment classification and the dashboard need.

BEGIN;

CREATE TABLE IF NOT EXISTS games (
    app_id        integer     PRIMARY KEY CHECK (app_id > 0),
    name          text        NOT NULL,
    app_type      text,
    is_free       boolean     NOT NULL DEFAULT false,
    release_date  date,
    coming_soon   boolean     NOT NULL DEFAULT false,
    developers    text[]      NOT NULL DEFAULT '{}',
    publishers    text[]      NOT NULL DEFAULT '{}',
    genres        text[]      NOT NULL DEFAULT '{}',
    tags          text[]      NOT NULL DEFAULT '{}',
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE games IS
    'One row per tracked Steam app. Store details are refreshed by the collector; daily numbers live in game_snapshots.';
COMMENT ON COLUMN games.app_id IS 'Steam app ID (the number in store.steampowered.com/app/<app_id>).';
COMMENT ON COLUMN games.app_type IS 'Steam app type from the store API, e.g. game, dlc, demo.';
COMMENT ON COLUMN games.release_date IS 'Release date as parsed from the store API; NULL when unknown or not yet released.';
COMMENT ON COLUMN games.coming_soon IS 'True while the store page says the game is not released yet.';
COMMENT ON COLUMN games.genres IS 'Steam store genres, e.g. {Action,Indie}. Used by segment classification.';
COMMENT ON COLUMN games.tags IS 'Steam user tags, e.g. {Roguelike,Cozy}. Used by segment classification.';
COMMENT ON COLUMN games.updated_at IS 'When the collector last refreshed this row from the store API.';

-- Supabase exposes the public schema over its REST API. RLS with no policies blocks anon/authenticated
-- access; the collector (table owner) and the analytics views are unaffected.
ALTER TABLE games ENABLE ROW LEVEL SECURITY;

COMMIT;
