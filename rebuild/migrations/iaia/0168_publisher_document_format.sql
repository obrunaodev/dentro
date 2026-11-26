ALTER TABLE public.dentro_iaia_dossier_extraction_document
    DROP CONSTRAINT dentro_iaia_dossier_extraction_document_format_check,
    ADD CHECK (format IN ('pdf','html','gazette_json'))
