CREATE TABLE public.dentro_app_collective_authorization (
 act_key char(64) PRIMARY KEY CHECK (act_key ~ '^[0-9a-f]{64}$'),
 identity jsonb NOT NULL UNIQUE,
 parent_id uuid NOT NULL
)
