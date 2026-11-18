CREATE TABLE public.dentro_app_command_outbox (
 sequence bigint PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9007199254740991),
 message_id uuid NOT NULL UNIQUE,
 envelope bytea NOT NULL CHECK (octet_length(envelope) BETWEEN 1 AND 65536),
 envelope_digest char(64) NOT NULL CHECK (envelope_digest ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
