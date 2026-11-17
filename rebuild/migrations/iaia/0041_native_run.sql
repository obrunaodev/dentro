CREATE TABLE public.dentro_iaia_native_run (
 run_id char(64) PRIMARY KEY CHECK (run_id ~ '^[a-f0-9]{64}$'),
 source_key text NOT NULL, listing_key text NOT NULL, publication_id char(64) NOT NULL, item_digest char(64) NOT NULL,
 scan_id char(64) NOT NULL REFERENCES public.dentro_iaia_listing_scan(scan_id),
 route_generation integer NOT NULL CHECK (route_generation>0),
 content_digest char(64) NOT NULL REFERENCES public.dentro_iaia_public_document_body(content_digest),
 method_name text NOT NULL CHECK (method_name='poppler-bbox-layout'), method_version varchar(32) NOT NULL,
 configuration_digest char(64) NOT NULL, configuration jsonb NOT NULL CHECK (octet_length(configuration::text)<=4096),
 policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_native_policy(revision),
 page_count integer NOT NULL CHECK (page_count BETWEEN 1 AND 2000),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY (source_key,listing_key,publication_id,item_digest)
 REFERENCES public.dentro_iaia_listing_edition_version(source_key,listing_key,native_id,item_digest)
)
