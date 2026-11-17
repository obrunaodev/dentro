ALTER TABLE public.dentro_iaia_listing_page
 ADD COLUMN public_body_digest char(64) REFERENCES public.dentro_iaia_public_document_body(content_digest),
 ADD CONSTRAINT listing_public_pdf_receipt CHECK (public_body_digest IS NULL OR
   (body_digest IS NOT NULL AND public_body_digest=body_digest AND raw_body IS NULL
    AND coalesce(discovery_evidence->'receipt'->>'content_type','')='application/pdf'
    AND coalesce(discovery_evidence->'receipt'->>'sha256','')=public_body_digest))
