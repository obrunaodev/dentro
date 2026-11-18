CREATE TABLE public.dentro_iaia_daily_edition_outbox (
 sequence bigint PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9007199254740991),
 message_id uuid NOT NULL UNIQUE,
 candidate_id char(64) NOT NULL UNIQUE REFERENCES public.dentro_iaia_daily_edition_intake(candidate_id),
 institution_id text NOT NULL CHECK (institution_id ~ '^institution:[a-f0-9]{64}$'),
 opening_number integer NOT NULL CHECK (opening_number BETWEEN 1 AND 9999),
 signed_year smallint NOT NULL CHECK (signed_year BETWEEN 1900 AND 9999),
 contest_id uuid NOT NULL UNIQUE,
 envelope jsonb NOT NULL CHECK (jsonb_typeof(envelope)='object' AND octet_length(envelope::text)<=65536),
 envelope_digest char(64) NOT NULL CHECK (envelope_digest ~ '^[a-f0-9]{64}$'),
 ack jsonb,
 acknowledged_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE (institution_id,opening_number,signed_year),
 CHECK ((ack IS NULL)=(acknowledged_at IS NULL))
)
