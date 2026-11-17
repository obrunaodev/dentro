ALTER TABLE public.dentro_iaia_listing_page
 ALTER COLUMN raw_body DROP NOT NULL,
 ADD COLUMN discovery_evidence jsonb CHECK (jsonb_typeof(discovery_evidence) = 'object' AND octet_length(discovery_evidence::text) <= 2097152),
 ADD CONSTRAINT listing_page_body_or_reference CHECK (raw_body IS NOT NULL OR discovery_evidence IS NOT NULL)
