CREATE TABLE public.dentro_iaia_native_candidate (
 cache_key char(64) PRIMARY KEY CHECK (cache_key ~ '^[a-f0-9]{64}$'),
 candidate_id char(64) NOT NULL UNIQUE CHECK (candidate_id ~ '^[a-f0-9]{64}$'),
 content_digest char(64) NOT NULL REFERENCES public.dentro_iaia_public_document_body(content_digest),
 page integer NOT NULL CHECK (page BETWEEN 1 AND 2000),
 region text NOT NULL CHECK (region='full-page'),
 method_name text NOT NULL CHECK (method_name='poppler-bbox-layout'),
 method_version varchar(32) NOT NULL, configuration_digest char(64) NOT NULL,
 candidate jsonb NOT NULL CHECK (jsonb_typeof(candidate)='object' AND octet_length(candidate::text)<=8388608),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE (content_digest,page,region,method_name,method_version,configuration_digest)
)
