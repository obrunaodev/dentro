CREATE TABLE public.dentro_iaia_daily_dou_read (
 schedule_key char(64) NOT NULL,
 observation_day date NOT NULL,
 PRIMARY KEY (schedule_key, observation_day),
 FOREIGN KEY (schedule_key, observation_day)
  REFERENCES public.dentro_iaia_source_recheck_observation(schedule_key, observation_day)
)
