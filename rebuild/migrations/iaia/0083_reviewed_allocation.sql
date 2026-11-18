CREATE TABLE public.dentro_iaia_reviewed_allocation (
 candidate_id char(64) PRIMARY KEY CHECK (candidate_id ~ '^[a-f0-9]{64}$'),
 run_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_run(run_id),
 origin_id char(64) NOT NULL REFERENCES public.dentro_iaia_public_document_origin(origin_id),
 page integer NOT NULL CHECK (page BETWEEN 1 AND 2000),
 qualification_id char(64) NOT NULL REFERENCES public.dentro_iaia_layout_qualification(decision_id),
 rule_version integer NOT NULL CHECK (rule_version = 1),
 locators jsonb NOT NULL CHECK (jsonb_typeof(locators) = 'object' AND octet_length(locators::text) <= 1024),
 evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence) = 'object'
     AND octet_length(evidence::text) <= 16384 AND evidence @> '{"fact_approval": false}'),
 evidence_sha256 char(64) NOT NULL CHECK (evidence_sha256 ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
