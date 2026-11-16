CREATE TABLE public.dentro_iaia_listing_edition_version (
 source_key text NOT NULL CHECK (length(source_key) BETWEEN 1 AND 120),
 listing_key text NOT NULL CHECK (length(listing_key) BETWEEN 1 AND 120),
 native_id text NOT NULL CHECK (length(native_id) BETWEEN 1 AND 240),
 item_digest char(64) NOT NULL CHECK (item_digest ~ '^[a-f0-9]{64}$'),
 item jsonb NOT NULL CHECK (jsonb_typeof(item) = 'object'),
 first_scan_id char(64) NOT NULL,
 first_page integer NOT NULL,
 first_ordinal integer NOT NULL,
 PRIMARY KEY (source_key, listing_key, native_id, item_digest),
 FOREIGN KEY (first_scan_id, first_page, first_ordinal)
 REFERENCES public.dentro_iaia_listing_item(scan_id, page_number, ordinal)
)
