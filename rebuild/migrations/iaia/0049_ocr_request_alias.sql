CREATE TABLE public.dentro_iaia_ocr_request_alias (
 cache_key char(64) PRIMARY KEY CHECK (cache_key ~ '^[a-f0-9]{64}$'),
 candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_ocr_candidate(candidate_id),
 requested_crop jsonb NOT NULL CHECK (jsonb_typeof(requested_crop) IN ('array','string')),
 runtime_digest char(64) NOT NULL CHECK (runtime_digest ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
