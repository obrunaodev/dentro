CREATE TABLE public.dentro_iaia_official_availability_outbox (
 sequence bigint PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9007199254740991),
 message_id uuid NOT NULL UNIQUE,
 contest_id uuid NOT NULL,
 evidence_digest char(64) NOT NULL CHECK (evidence_digest ~ '^[a-f0-9]{64}$'),
 envelope jsonb NOT NULL CHECK (jsonb_typeof(envelope)='object'),
 envelope_digest char(64) NOT NULL CHECK (envelope_digest ~ '^[a-f0-9]{64}$'),
 ack jsonb,
 acknowledged_at timestamptz,
 UNIQUE(contest_id,evidence_digest),
 CHECK ((ack IS NULL)=(acknowledged_at IS NULL))
)
