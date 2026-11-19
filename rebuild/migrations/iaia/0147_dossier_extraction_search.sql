CREATE INDEX dentro_iaia_dossier_extraction_search
ON public.dentro_iaia_dossier_extraction_unit
USING gin (to_tsvector('portuguese',text_content))
WHERE state = 'indexed'
