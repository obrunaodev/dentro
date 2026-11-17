CREATE TABLE public.dentro_iaia_discovery_candidate (
 scan_id char(64) NOT NULL REFERENCES public.dentro_iaia_listing_scan(scan_id),
 publication_id char(64) NOT NULL CHECK (publication_id ~ '^[a-f0-9]{64}$'),
 document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object' AND octet_length(document::text) <= 131072),
 PRIMARY KEY (scan_id, publication_id)
)
