CREATE TABLE public.dentro_iaia_legacy_edition_recovery (
 candidate_id char(64) PRIMARY KEY REFERENCES public.dentro_iaia_daily_edition_intake(candidate_id),
 authorization_key char(64) NOT NULL CHECK (authorization_key ~ '^[a-f0-9]{64}$'),
 reference_sequence bigint NOT NULL UNIQUE REFERENCES public.dentro_iaia_official_outbox(sequence),
 proof jsonb NOT NULL CHECK (jsonb_typeof(proof)='object' AND octet_length(proof::text)<=32768),
 proof_digest char(64) NOT NULL CHECK (proof_digest ~ '^[a-f0-9]{64}$'),
 retained_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
