CREATE TABLE public.dentro_iaia_official_withdrawal (
 sequence bigint PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9007199254740991),
 message_id uuid NOT NULL UNIQUE,
 reference_sequence bigint NOT NULL UNIQUE REFERENCES public.dentro_iaia_official_outbox(sequence),
 cause_id bigint NOT NULL REFERENCES public.dentro_iaia_official_hold(cause_id),
 envelope jsonb NOT NULL CHECK (jsonb_typeof(envelope)='object' AND octet_length(envelope::text)<=65536),
 envelope_digest char(64) NOT NULL CHECK (envelope_digest ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (sequence>reference_sequence)
)
