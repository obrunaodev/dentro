CREATE INDEX dentro_iaia_official_act_intake_ready
 ON public.dentro_iaia_official_act_intake(available_at,publication_day)
 WHERE state='pending'
