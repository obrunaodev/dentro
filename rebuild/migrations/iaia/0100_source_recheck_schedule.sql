CREATE TABLE public.dentro_iaia_source_recheck_schedule (
 schedule_key char(64) PRIMARY KEY CHECK (schedule_key ~ '^[0-9a-f]{64}$'),
 kind text NOT NULL CHECK (kind IN ('range', 'handoff')),
 target jsonb NOT NULL CHECK (jsonb_typeof(target)='object' AND octet_length(target::text)<=524288),
 first_day date NOT NULL,
 due_day date NOT NULL CHECK (due_day>=first_day),
 available_at timestamptz NOT NULL,
 lease_token uuid,
 leased_until timestamptz,
 enabled boolean NOT NULL DEFAULT true,
 CHECK ((lease_token IS NULL)=(leased_until IS NULL))
)
