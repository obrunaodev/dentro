CREATE TABLE public.dentro_iaia_joint_reference_outbox (
 sequence bigint PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9007199254740991),
 message_id uuid NOT NULL UNIQUE,
 contest_id uuid NOT NULL UNIQUE,
 opening_key char(64) NOT NULL UNIQUE CHECK (opening_key ~ '^[a-f0-9]{64}$'),
 evidence_digest char(64) NOT NULL CHECK (evidence_digest ~ '^[a-f0-9]{64}$'),
 envelope jsonb NOT NULL CHECK (jsonb_typeof(envelope)='object' AND octet_length(envelope::text)<=65536),
 envelope_digest char(64) NOT NULL CHECK (envelope_digest ~ '^[a-f0-9]{64}$'),
 ack jsonb,
 acknowledged_at timestamptz,
 CHECK ((ack IS NULL)=(acknowledged_at IS NULL))
)
