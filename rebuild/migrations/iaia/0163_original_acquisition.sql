CREATE TABLE public.dentro_iaia_original_acquisition (
    contest_id uuid NOT NULL,
    source_url text NOT NULL,
    content_digest char(64) NOT NULL CHECK (content_digest ~ '^[a-f0-9]{64}$'),
    sequence bigint NOT NULL REFERENCES public.dentro_iaia_official_act_outbox(sequence),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','archived','held')),
    attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    byte_count integer CHECK (byte_count > 0),
    issue text,
    PRIMARY KEY (contest_id,source_url,content_digest),
    CHECK ((state='archived')=(byte_count IS NOT NULL))
)
