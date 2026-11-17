CREATE TABLE public.dentro_iaia_vision_gap_assessment (
 assessment_id char(64) PRIMARY KEY CHECK (assessment_id ~ '^[a-f0-9]{64}$'),
 run_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_run(run_id),
 native_candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_candidate(candidate_id),
 native_policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_native_policy(revision),
 verification_policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_pixel_verification_policy(revision),
 page integer NOT NULL CHECK (page BETWEEN 1 AND 2000),
 rule_version integer NOT NULL CHECK (rule_version=1),
 state varchar(32) NOT NULL CHECK (state IN ('deterministic_supported','literal_unresolved','structural_pending','engineering_pending')),
 gap jsonb NOT NULL CHECK (jsonb_typeof(gap)='object' AND octet_length(gap::text)<=4096),
 assessment jsonb NOT NULL CHECK (jsonb_typeof(assessment)='object' AND octet_length(assessment::text)<=65536),
 dispatch_authorized boolean NOT NULL DEFAULT false CHECK (dispatch_authorized=false),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(run_id,native_policy_revision,verification_policy_revision,assessment_id)
)
