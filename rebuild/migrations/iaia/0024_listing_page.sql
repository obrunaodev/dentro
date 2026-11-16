CREATE TABLE public.dentro_iaia_listing_page (
 scan_id char(64) NOT NULL REFERENCES public.dentro_iaia_listing_scan(scan_id),
 page_number integer NOT NULL CHECK (page_number >= 0),
 source_url text NOT NULL CHECK (length(source_url) BETWEEN 1 AND 2048),
 body_digest char(64) NOT NULL CHECK (body_digest ~ '^[a-f0-9]{64}$'),
 raw_body bytea NOT NULL CHECK (octet_length(raw_body) BETWEEN 1 AND 3145728),
 items_digest char(64) NOT NULL CHECK (items_digest ~ '^[a-f0-9]{64}$'),
 item_count integer NOT NULL CHECK (item_count BETWEEN 0 AND 10000),
 terminal boolean NOT NULL,
 committed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (scan_id, page_number)
)
