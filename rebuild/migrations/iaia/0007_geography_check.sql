CREATE TABLE public.dentro_iaia_geography_check (
 check_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 snapshot_digest char(64) NOT NULL REFERENCES public.dentro_iaia_geography_snapshot(snapshot_digest),
 first_retrieved_at timestamptz NOT NULL,
 last_retrieved_at timestamptz NOT NULL,
 checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (last_retrieved_at >= first_retrieved_at)
)
