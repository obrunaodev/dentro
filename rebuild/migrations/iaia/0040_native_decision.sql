CREATE TABLE public.dentro_iaia_native_decision (
 decision_id char(64) PRIMARY KEY CHECK (decision_id ~ '^[a-f0-9]{64}$'),
 candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_candidate(candidate_id),
 policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_native_policy(revision),
 decision jsonb NOT NULL CHECK (jsonb_typeof(decision)='object' AND octet_length(decision::text)<=32768),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE (candidate_id,policy_revision)
)
