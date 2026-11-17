CREATE TABLE public.dentro_iaia_layout_candidate (
 cache_key char(64) PRIMARY KEY CHECK (cache_key ~ '^[a-f0-9]{64}$'),
 candidate_id char(64) NOT NULL UNIQUE CHECK (candidate_id ~ '^[a-f0-9]{64}$'),
 content_digest char(64) NOT NULL REFERENCES public.dentro_iaia_public_document_body(content_digest),
 page integer NOT NULL CHECK (page BETWEEN 1 AND 2000),
 method_version varchar(32) NOT NULL, models_digest char(64) NOT NULL,
 configuration_digest char(64) NOT NULL,
 candidate jsonb NOT NULL CHECK (jsonb_typeof(candidate)='object' AND octet_length(candidate::text)<=16777216),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(content_digest,page,method_version,models_digest,configuration_digest)
)
