CREATE TABLE public.dentro_app_transfer_inbox (
 sequence bigint PRIMARY KEY CHECK (sequence > 0), message_id uuid NOT NULL UNIQUE,
 envelope_digest char(64) NOT NULL, ack jsonb NOT NULL,
 committed_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
