ALTER TABLE public.dentro_iaia_dossier_queue
 DROP CONSTRAINT dentro_iaia_dossier_queue_state_check,
 ADD CHECK (state IN ('pending','complete','partial','event_resolved'))
