-- 011_create_launch_outcomes.sql
-- Why: a check compares a game with similar past games by how many reviews they got in their
-- first 12 months. Those numbers come from Steam's review graph (one request per game) and
-- never change once a game is a year old, so they're saved here and reused by later checks.
-- Only adds a table.

BEGIN;

CREATE TABLE IF NOT EXISTS launch_outcomes (
    app_id            integer     PRIMARY KEY CHECK (app_id > 0),
    launch_date       date        NOT NULL,
    reviews_by_month  integer[]   NOT NULL CHECK (cardinality(reviews_by_month) = 12),
    fetched_at        timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE launch_outcomes IS
    'First-year review counts for games at least a year old, from the store review graph. Games here do not need a games row.';
COMMENT ON COLUMN launch_outcomes.launch_date IS 'First day reviews could be posted (Early Access counts).';
COMMENT ON COLUMN launch_outcomes.reviews_by_month IS
    'Running total of reviews (all languages, positive + negative) by the end of months 1-12 after launch. Month 1 is the launch month.';

ALTER TABLE launch_outcomes ENABLE ROW LEVEL SECURITY;

COMMIT;
