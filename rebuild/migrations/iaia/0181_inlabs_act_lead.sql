-- The opening words of an act's text, so a listing excerpt can be compared without reading the stored text.
ALTER TABLE public.dentro_iaia_inlabs_act ADD COLUMN lead varchar(1000)
