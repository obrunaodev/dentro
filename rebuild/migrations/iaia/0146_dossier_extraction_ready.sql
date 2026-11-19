CREATE INDEX dentro_iaia_dossier_extraction_ready
ON public.dentro_iaia_dossier_extraction_unit (content_digest,unit)
WHERE state IN ('pending','cpu_failed','vision_pending')
