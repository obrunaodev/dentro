CREATE TABLE public.dentro_iaia_deepseek_scout (
    scope text NOT NULL,
    kind text NOT NULL,
    day date NOT NULL,
    reference_url text NOT NULL,
    claimed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    outcome jsonb CHECK (outcome IS NULL OR octet_length(outcome::text) <= 16384),
    PRIMARY KEY (scope,kind,day),
    FOREIGN KEY (scope,kind) REFERENCES public.dentro_iaia_official_source_discovery (scope,kind)
)
