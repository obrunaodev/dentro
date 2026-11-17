CREATE TABLE public.dentro_iaia_pixel_verification_alias (
 cache_key char(64) PRIMARY KEY CHECK (cache_key ~ '^[a-f0-9]{64}$'),
 candidate_id char(64) NOT NULL REFERENCES public.dentro_iaia_pixel_verification_candidate(candidate_id),
 target_crop jsonb NOT NULL CHECK (jsonb_typeof(target_crop)='array' AND jsonb_array_length(target_crop)=4),
 context_crop jsonb NOT NULL CHECK (jsonb_typeof(context_crop)='array' AND jsonb_array_length(context_crop)=4),
 profile_digest char(64) NOT NULL CHECK (profile_digest ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
