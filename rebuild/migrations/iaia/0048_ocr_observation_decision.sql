CREATE TABLE public.dentro_iaia_ocr_observation_decision (
 decision_id char(64) PRIMARY KEY CHECK (decision_id ~ '^[a-f0-9]{64}$'),
 native_candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_candidate(candidate_id),
 ocr_candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_ocr_candidate(candidate_id),
 native_policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_native_policy(revision),
 rule_version integer NOT NULL CHECK (rule_version=1),
 decision jsonb NOT NULL CHECK (jsonb_typeof(decision)='object' AND octet_length(decision::text)<=8388608),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(native_candidate_id,ocr_candidate_id,native_policy_revision,rule_version)
)
