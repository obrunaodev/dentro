CREATE TABLE public.dentro_app_account_session (
 token_digest char(64) PRIMARY KEY CHECK (token_digest ~ '^[a-f0-9]{64}$'),
 owner_id uuid NOT NULL REFERENCES public.dentro_app_account(owner_id),
 csrf_token char(64) NOT NULL CHECK (csrf_token ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL, revoked_at timestamptz,
 CHECK (expires_at > created_at AND expires_at <= created_at + interval '12 hours'),
 UNIQUE (owner_id, token_digest)
)
