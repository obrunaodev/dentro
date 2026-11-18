ALTER TABLE public.dentro_iaia_source_recheck_observation ADD COLUMN target jsonb
 CHECK (jsonb_typeof(target)='object' AND octet_length(target::text)<=524288)
