CREATE TABLE public.dentro_iaia_transfer_outbox (
 sequence bigint PRIMARY KEY CHECK (sequence > 0), message_id uuid NOT NULL UNIQUE,
 envelope jsonb NOT NULL, envelope_digest char(64) NOT NULL,
 ack jsonb, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 acknowledged_at timestamptz
)
