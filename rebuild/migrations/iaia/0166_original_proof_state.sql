ALTER TABLE public.dentro_iaia_original_acquisition
    DROP CONSTRAINT dentro_iaia_original_acquisition_state_check,
    ADD CONSTRAINT dentro_iaia_original_acquisition_state_check CHECK (state IN ('pending','archived','held','composite'))
