CREATE INDEX dentro_iaia_dossier_queue_ready
 ON public.dentro_iaia_dossier_queue (next_attempt,contest_id) WHERE state='pending'
