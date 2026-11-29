-- 002_create_segments.sql
-- Why: genre segments (e.g. Roguelike, Cozy Sim) that games are grouped into. Rows are seeded by
-- later migrations and must match the slugs in config/segments.yaml.

BEGIN;

CREATE TABLE IF NOT EXISTS segments (
    segment_id   integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug         text        NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9]+(_[a-z0-9]+)*$'),
    name         text        NOT NULL,
    description  text,
    created_at   timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE segments IS
    'Genre segments shown on the dashboard. One row per segment; rules live in config/segments.yaml.';
COMMENT ON COLUMN segments.slug IS 'Stable lowercase snake_case key, matching the slug in config/segments.yaml.';
COMMENT ON COLUMN segments.name IS 'Display name shown on the dashboard.';

ALTER TABLE segments ENABLE ROW LEVEL SECURITY;

COMMIT;
