ALTER TABLE public.dentro_iaia_listing_page
 ALTER COLUMN body_digest DROP NOT NULL,
 ADD CONSTRAINT listing_page_digest_or_failure CHECK (body_digest IS NOT NULL OR discovery_evidence ? 'failure')
