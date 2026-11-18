CREATE TABLE public.dentro_iaia_command_inbox (
 sequence bigint PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9007199254740991),
 message_id uuid NOT NULL UNIQUE,
 envelope_digest char(64) NOT NULL CHECK (envelope_digest ~ '^[0-9a-f]{64}$'),
 ack jsonb NOT NULL,
 committed_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
