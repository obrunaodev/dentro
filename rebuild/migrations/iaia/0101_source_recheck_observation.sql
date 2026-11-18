CREATE TABLE public.dentro_iaia_source_recheck_observation (
 schedule_key char(64) NOT NULL REFERENCES public.dentro_iaia_source_recheck_schedule(schedule_key),
 observation_day date NOT NULL,
 state text NOT NULL CHECK (state IN ('pending', 'complete', 'incomplete', 'unavailable')),
 result jsonb NOT NULL CHECK (jsonb_typeof(result)='object' AND octet_length(result::text)<=16384),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (schedule_key, observation_day)
)
