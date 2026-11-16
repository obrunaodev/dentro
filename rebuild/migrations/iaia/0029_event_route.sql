CREATE TABLE public.dentro_iaia_event_route_check (
 check_id char(64) PRIMARY KEY CHECK (check_id ~ '^[a-f0-9]{64}$'),
 check_sequence bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
 route_key text NOT NULL CHECK (length(route_key) BETWEEN 1 AND 120),
 policy_digest char(64) NOT NULL CHECK (policy_digest ~ '^[a-f0-9]{64}$'),
 policy jsonb NOT NULL CHECK (jsonb_typeof(policy) = 'object'),
 result jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
 state text NOT NULL CHECK (state IN ('qualified','unresolved')),
 checked_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
