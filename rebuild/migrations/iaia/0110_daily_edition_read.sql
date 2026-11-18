CREATE TABLE public.dentro_iaia_daily_edition_read (
 schedule_key char(64) NOT NULL,
 observation_day date NOT NULL,
 publication_day date NOT NULL,
 receipt_digest char(64) NOT NULL CHECK (receipt_digest ~ '^[a-f0-9]{64}$'),
 state text NOT NULL CHECK (state IN ('read','unresolved')),
 reason text,
 PRIMARY KEY (schedule_key,observation_day,publication_day),
 FOREIGN KEY (schedule_key,observation_day)
  REFERENCES public.dentro_iaia_source_recheck_observation(schedule_key,observation_day),
 CHECK ((state='unresolved')=(reason IS NOT NULL))
)
