CREATE TABLE public.dentro_iaia_source_discovery_attempt (
    scope text PRIMARY KEY,
    attempts integer NOT NULL DEFAULT 0,
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    lease uuid,
    receipt jsonb CHECK (receipt IS NULL OR octet_length(receipt::text)<=65536)
)
