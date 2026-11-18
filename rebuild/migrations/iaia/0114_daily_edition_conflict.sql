CREATE TABLE public.dentro_iaia_daily_edition_conflict (
 candidate_id char(64) PRIMARY KEY CHECK (candidate_id ~ '^[a-f0-9]{64}$'),
 receipt_digest char(64) NOT NULL CHECK (receipt_digest ~ '^[a-f0-9]{64}$'),
 detected_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
