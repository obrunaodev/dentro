ALTER TABLE public.dentro_iaia_mixed_region_decision
 DROP CONSTRAINT dentro_iaia_mixed_region_decision_status_check,
 ADD CONSTRAINT dentro_iaia_mixed_region_decision_status_check CHECK (status IN ('requested','held','observations_pending','failed'))
