CREATE TABLE public.dentro_iaia_discovery_frontier (
 scan_id char(64) PRIMARY KEY REFERENCES public.dentro_iaia_listing_scan(scan_id),
 frontier jsonb NOT NULL CHECK (jsonb_typeof(frontier) = 'object' AND octet_length(frontier::text) <= 2097152)
)
