CREATE TABLE public.dentro_app_official_lifecycle_revision (
 contest_id uuid NOT NULL,
 revision bigint NOT NULL CHECK (revision BETWEEN 1 AND 9007199254740991),
 payload_digest char(64) NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}$'),
 payload jsonb NOT NULL,
 message_id uuid NOT NULL UNIQUE REFERENCES public.dentro_app_transfer_inbox(message_id) DEFERRABLE INITIALLY DEFERRED,
 synchronized_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (contest_id, revision)
)
