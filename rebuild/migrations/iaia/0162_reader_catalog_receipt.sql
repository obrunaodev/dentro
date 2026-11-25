ALTER TABLE public.dentro_iaia_official_act_intake
 ADD COLUMN lifecycle_sequence bigint REFERENCES public.dentro_iaia_official_act_outbox(sequence)
 CHECK (lifecycle_sequence IS NULL OR state='delivered_to_outbox')
