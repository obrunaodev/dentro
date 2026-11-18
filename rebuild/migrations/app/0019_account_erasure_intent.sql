CREATE TABLE public.dentro_app_account_erasure_intent (
 owner_id uuid PRIMARY KEY,
 request_id uuid NOT NULL,
 command_id uuid NOT NULL UNIQUE,
 authorization_revision bigint NOT NULL CHECK (authorization_revision BETWEEN 2 AND 9007199254740991),
 deletion_revision bigint NOT NULL CHECK (deletion_revision BETWEEN 1 AND 9007199254740991),
 requested_at timestamptz NOT NULL
)
