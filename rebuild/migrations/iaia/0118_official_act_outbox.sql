CREATE TABLE public.dentro_iaia_official_act_outbox (
 sequence bigint PRIMARY KEY CHECK (sequence BETWEEN 1 AND 9007199254740991),
 message_id uuid NOT NULL UNIQUE,
 contest_id uuid NOT NULL,
 revision bigint NOT NULL,
 envelope jsonb NOT NULL CHECK (jsonb_typeof(envelope)='object'),
 envelope_digest char(64) NOT NULL CHECK (envelope_digest ~ '^[a-f0-9]{64}$'),
 ack jsonb,
 acknowledged_at timestamptz,
 UNIQUE(contest_id,revision),
 FOREIGN KEY(contest_id,revision) REFERENCES public.dentro_iaia_official_act_snapshot(contest_id,revision),
 CHECK ((ack IS NULL)=(acknowledged_at IS NULL))
)
