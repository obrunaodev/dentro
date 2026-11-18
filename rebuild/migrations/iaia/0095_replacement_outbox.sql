CREATE TABLE public.dentro_iaia_replacement_outbox (
 sequence bigint PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9007199254740991),
 message_id uuid NOT NULL UNIQUE,
 contest_id uuid NOT NULL,
 revision bigint NOT NULL CHECK (revision BETWEEN 1 AND 9007199254740991),
 proof_id char(64) NOT NULL REFERENCES public.dentro_iaia_handoff_replacement_row(proof_id),
 variant text NOT NULL CHECK (variant IN ('reviewed_replacement','replacement_hold')),
 envelope jsonb NOT NULL CHECK (jsonb_typeof(envelope)='object' AND octet_length(envelope::text)<=65536),
 envelope_digest char(64) NOT NULL CHECK (envelope_digest ~ '^[0-9a-f]{64}$'),
 ack jsonb CHECK (ack IS NULL OR (jsonb_typeof(ack)='object' AND octet_length(ack::text)<=4096)),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 acknowledged_at timestamptz,
 CHECK ((ack IS NULL)=(acknowledged_at IS NULL)),
 UNIQUE (contest_id,revision),
 UNIQUE (proof_id,variant)
)
