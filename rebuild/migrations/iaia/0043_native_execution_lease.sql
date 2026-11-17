CREATE TABLE public.dentro_iaia_native_execution_lease (
 cache_key char(64) PRIMARY KEY CHECK (cache_key ~ '^[a-f0-9]{64}$'),
 state text NOT NULL CHECK (state IN ('leased','available','complete','exhausted')),
 lease_token uuid, expires_at timestamptz,
 attempts integer NOT NULL CHECK (attempts BETWEEN 0 AND 3),
 lifetime_attempts bigint NOT NULL CHECK (lifetime_attempts>=attempts),
 operator_retries integer NOT NULL DEFAULT 0 CHECK (operator_retries>=0),
 last_retry_reason varchar(500), last_failure jsonb,
 CHECK ((state='leased')=(lease_token IS NOT NULL AND expires_at IS NOT NULL))
)
