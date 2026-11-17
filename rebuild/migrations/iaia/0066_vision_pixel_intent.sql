CREATE TABLE public.dentro_iaia_vision_pixel_intent (
 intent_id char(64) PRIMARY KEY CHECK (intent_id ~ '^[a-f0-9]{64}$'),
 assessment_id char(64) NOT NULL REFERENCES public.dentro_iaia_vision_gap_assessment(assessment_id),
 physical_key char(64) NOT NULL CHECK (physical_key ~ '^[a-f0-9]{64}$'),
 profile_digest char(64) NOT NULL CHECK (profile_digest ~ '^[a-f0-9]{64}$'),
 profile jsonb NOT NULL CHECK (jsonb_typeof(profile)='object' AND octet_length(profile::text)<=32768),
 input jsonb NOT NULL CHECK (jsonb_typeof(input)='object' AND octet_length(input::text)<=32768),
 dispatch_authorized boolean NOT NULL DEFAULT false CHECK (dispatch_authorized=false),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(assessment_id,profile_digest)
)
