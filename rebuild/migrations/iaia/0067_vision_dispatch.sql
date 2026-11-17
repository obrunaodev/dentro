CREATE TABLE public.dentro_iaia_vision_dispatch_record (
 lease_token uuid PRIMARY KEY,
 physical_key char(64) NOT NULL REFERENCES public.dentro_iaia_native_execution_lease(cache_key),
 intent_id char(64) NOT NULL REFERENCES public.dentro_iaia_vision_pixel_intent(intent_id),
 lifetime_attempt bigint CHECK (lifetime_attempt>=1),
 admission jsonb NOT NULL CHECK (jsonb_typeof(admission)='object' AND octet_length(admission::text)<=4096),
 outcome text NOT NULL CHECK (outcome IN ('waiting','unavailable','unknown','transcribed','unreadable','refused','invalid_response')),
 retry_at timestamptz,
 candidate_id char(64) REFERENCES public.dentro_iaia_pixel_verification_candidate(candidate_id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 recorded_at timestamptz,
 UNIQUE NULLS NOT DISTINCT (physical_key,lifetime_attempt),
 CHECK ((lifetime_attempt IS NULL)=(outcome IN ('waiting','unavailable'))),
 CHECK ((lifetime_attempt IS NULL)=(retry_at IS NOT NULL)),
 CHECK ((recorded_at IS NULL)=(candidate_id IS NULL)),
 CHECK (candidate_id IS NULL OR lifetime_attempt IS NOT NULL),
 CHECK (outcome IN ('waiting','unavailable','unknown') OR candidate_id IS NOT NULL)
)
