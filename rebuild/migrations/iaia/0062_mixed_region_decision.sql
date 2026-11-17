CREATE TABLE public.dentro_iaia_mixed_region_decision (
 region_id char(64) PRIMARY KEY CHECK (region_id ~ '^[a-f0-9]{64}$'),
 run_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_run(run_id),
 native_candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_candidate(candidate_id),
 native_policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_native_policy(revision),
 page integer NOT NULL CHECK (page BETWEEN 1 AND 2000),
 request_key char(64) NOT NULL CHECK (request_key ~ '^[a-f0-9]{64}$'),
 rule_version integer NOT NULL CHECK (rule_version=1),
 status varchar(32) NOT NULL CHECK (status IN ('held','observations_pending','failed')),
 request jsonb NOT NULL CHECK (jsonb_typeof(request)='object' AND octet_length(request::text)<=32768),
 plan jsonb NOT NULL CHECK (jsonb_typeof(plan)='object' AND octet_length(plan::text)<=65536),
 observation_decision_id char(64) REFERENCES public.dentro_iaia_ocr_observation_decision(decision_id),
 failure jsonb CHECK (jsonb_typeof(failure)='object' AND octet_length(failure::text)<=2048),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK ((status='observations_pending')=(observation_decision_id IS NOT NULL)),
 CHECK ((status='failed')=(failure IS NOT NULL)),
 UNIQUE(run_id,native_candidate_id,native_policy_revision,request_key,status,region_id)
)
