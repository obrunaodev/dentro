ALTER TABLE public.dentro_iaia_daily_edition_read
 ADD COLUMN attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
 ADD COLUMN next_attempt timestamptz,
 ADD CHECK (next_attempt IS NULL OR (state='unresolved' AND attempts BETWEEN 1 AND 4))
