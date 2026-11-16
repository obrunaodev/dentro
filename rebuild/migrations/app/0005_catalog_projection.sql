CREATE TABLE public.dentro_app_catalog_projection (
 contest_id varchar(96) PRIMARY KEY, revision bigint NOT NULL CHECK (revision > 0),
 state text NOT NULL CHECK (state IN ('current', 'withdrawn')),
 payload jsonb NOT NULL, synchronized_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
