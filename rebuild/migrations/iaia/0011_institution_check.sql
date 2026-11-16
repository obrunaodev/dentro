CREATE TABLE public.dentro_iaia_institution_check (
 check_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 snapshot_digest char(64) NOT NULL REFERENCES public.dentro_iaia_institution_snapshot(snapshot_digest),
 source_observations jsonb NOT NULL CHECK (jsonb_typeof(source_observations) = 'array'),
 first_retrieved_at timestamptz NOT NULL,
 last_retrieved_at timestamptz NOT NULL,
 checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (last_retrieved_at >= first_retrieved_at)
)
