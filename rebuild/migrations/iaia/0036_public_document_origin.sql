CREATE TABLE public.dentro_iaia_public_document_origin (
 origin_id char(64) PRIMARY KEY CHECK (origin_id ~ '^[a-f0-9]{64}$'),
 source_key text NOT NULL, listing_key text NOT NULL,
 publication_id char(64) NOT NULL CHECK (publication_id ~ '^[a-f0-9]{64}$'),
 item_digest char(64) NOT NULL,
 source_url varchar(2048) NOT NULL, final_url varchar(2048) NOT NULL,
 content_digest char(64) NOT NULL REFERENCES public.dentro_iaia_public_document_body(content_digest),
 receipt_scan_id char(64) NOT NULL, receipt_page integer NOT NULL,
 route_generation integer NOT NULL CHECK (route_generation > 0),
 acquired_at timestamptz NOT NULL,
 committed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY (source_key,listing_key,publication_id,item_digest)
 REFERENCES public.dentro_iaia_listing_edition_version(source_key,listing_key,native_id,item_digest),
 FOREIGN KEY (receipt_scan_id,receipt_page)
 REFERENCES public.dentro_iaia_listing_page(scan_id,page_number),
 UNIQUE (source_key,listing_key,publication_id,item_digest,source_url,content_digest)
)
