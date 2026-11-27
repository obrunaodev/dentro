CREATE TABLE public.dentro_iaia_supplemental_archive (
    scope text NOT NULL CHECK (scope ~ '^municipal:executive:[0-9]{2}:[0-9]{7}$'),
    lead_url text NOT NULL CHECK (length(lead_url) BETWEEN 8 AND 2048),
    attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    lease uuid,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','verified','exhausted')),
    receipt jsonb CHECK (receipt IS NULL OR octet_length(receipt::text) <= 8192),
    PRIMARY KEY (scope, lead_url)
)
