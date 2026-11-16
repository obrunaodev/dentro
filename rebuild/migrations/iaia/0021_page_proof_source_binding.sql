ALTER TABLE public.dentro_iaia_municipal_page_proof
 ADD COLUMN source_digest char(64) REFERENCES public.dentro_iaia_institution_document(document_digest)
