CREATE TABLE public.dentro_iaia_source_recheck_advice (
    scope text NOT NULL,
    kind text NOT NULL,
    observation_day date NOT NULL,
    reference_url text NOT NULL,
    evidence_sha256 char(64) NOT NULL CHECK (evidence_sha256 ~ '^[a-f0-9]{64}$'),
    attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    lease uuid,
    result jsonb CHECK (result IS NULL OR octet_length(result::text) <= 8192),
    PRIMARY KEY (scope, kind, observation_day),
    FOREIGN KEY (scope, kind) REFERENCES public.dentro_iaia_official_source_discovery (scope, kind)
)
