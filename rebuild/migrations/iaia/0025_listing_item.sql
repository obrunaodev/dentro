CREATE TABLE public.dentro_iaia_listing_item (
 scan_id char(64) NOT NULL,
 page_number integer NOT NULL,
 ordinal integer NOT NULL CHECK (ordinal >= 0),
 native_id text NOT NULL CHECK (length(native_id) BETWEEN 1 AND 240),
 item jsonb NOT NULL CHECK (jsonb_typeof(item) = 'object'),
 PRIMARY KEY (scan_id, page_number, ordinal),
 UNIQUE (scan_id, native_id),
 FOREIGN KEY (scan_id, page_number) REFERENCES public.dentro_iaia_listing_page(scan_id, page_number)
)
