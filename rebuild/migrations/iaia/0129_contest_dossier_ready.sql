CREATE INDEX dentro_iaia_contest_dossier_ready ON public.dentro_iaia_contest_dossier(next_attempt)
 WHERE state='pending'
