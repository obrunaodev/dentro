CREATE TABLE public.dentro_iaia_listing_scan (
 scan_id char(64) PRIMARY KEY CHECK (scan_id ~ '^[a-f0-9]{64}$'),
 source_key text NOT NULL CHECK (length(source_key) BETWEEN 1 AND 120),
 listing_key text NOT NULL CHECK (length(listing_key) BETWEEN 1 AND 120),
 input_revision char(64) NOT NULL CHECK (input_revision ~ '^[a-f0-9]{64}$'),
 inputs jsonb NOT NULL CHECK (jsonb_typeof(inputs) = 'object'),
 next_page integer NOT NULL DEFAULT 0 CHECK (next_page >= 0),
 terminal boolean NOT NULL DEFAULT false,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE (source_key, listing_key, input_revision)
)
