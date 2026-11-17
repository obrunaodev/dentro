CREATE TABLE public.dentro_iaia_pixel_verification_candidate (
 candidate_id char(64) PRIMARY KEY CHECK (candidate_id ~ '^[a-f0-9]{64}$'),
 content_digest char(64) NOT NULL REFERENCES public.dentro_iaia_public_document_body(content_digest),
 page integer NOT NULL CHECK (page BETWEEN 1 AND 2000),
 profile_digest char(64) NOT NULL CHECK (profile_digest ~ '^[a-f0-9]{64}$'),
 profile jsonb NOT NULL CHECK (jsonb_typeof(profile)='object' AND octet_length(profile::text)<=32768),
 candidate jsonb NOT NULL CHECK (jsonb_typeof(candidate)='object' AND octet_length(candidate::text)<=65536),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
