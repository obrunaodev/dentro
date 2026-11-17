CREATE TABLE public.dentro_app_preference_command (
 owner_id uuid NOT NULL REFERENCES public.dentro_app_account(owner_id), request_id uuid NOT NULL,
 request_digest char(64) NOT NULL CHECK (request_digest ~ '^[a-f0-9]{64}$'),
 response jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (owner_id, request_id)
)
