CREATE TABLE public.dentro_iaia_official_act_snapshot (
 contest_id uuid NOT NULL,
 revision bigint NOT NULL CHECK (revision BETWEEN 1 AND 9007199254740991),
 evidence_digest char(64) NOT NULL CHECK (evidence_digest ~ '^[a-f0-9]{64}$'),
 snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot)='object' AND octet_length(snapshot::text)<=1048576),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (contest_id,revision),
 UNIQUE (contest_id,evidence_digest),
 CHECK (snapshot->>'contest_id'=contest_id::text AND snapshot->>'revision'=revision::text)
)
