-- 008_create_reviews.sql
-- Why: recent English review text per game, so the dashboard can compare the words players use
-- in positive vs negative reviews. No reviewer identity is stored.

BEGIN;

CREATE TABLE IF NOT EXISTS reviews (
    review_key       text         PRIMARY KEY CHECK (review_key ~ '^[0-9a-f]{64}$'),
    app_id           integer      NOT NULL REFERENCES games (app_id) ON DELETE CASCADE,
    recommended      boolean      NOT NULL,
    hours_on_record  numeric(9,1) CHECK (hours_on_record >= 0),
    posted_on        date,
    review_text      text         NOT NULL,
    fetched_at       timestamptz  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS reviews_app_id_posted_on_idx ON reviews (app_id, posted_on DESC);

COMMENT ON TABLE reviews IS
    'Recent English Steam reviews (about 100 newest per game). One row per review; no reviewer names or IDs.';
COMMENT ON COLUMN reviews.review_key IS 'SHA-256 of the review''s Steam link, used only to avoid storing a review twice.';
COMMENT ON COLUMN reviews.recommended IS 'True for "Recommended", false for "Not Recommended".';
COMMENT ON COLUMN reviews.hours_on_record IS 'Reviewer''s total hours in the game when the review was fetched.';

ALTER TABLE reviews ENABLE ROW LEVEL SECURITY;

COMMIT;
