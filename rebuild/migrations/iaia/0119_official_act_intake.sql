CREATE TABLE public.dentro_iaia_official_act_intake (
 run_id char(64) NOT NULL,
 root_id varchar(96) NOT NULL,
 publication_day date NOT NULL,
 attempt smallint NOT NULL,
 ordinal integer NOT NULL CHECK (ordinal>=0),
 state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','delivered_to_outbox','held')),
 reason text,
 tries smallint NOT NULL DEFAULT 0 CHECK(tries BETWEEN 0 AND 5),
 available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (run_id,root_id,publication_day,attempt,ordinal),
 FOREIGN KEY(run_id,root_id,publication_day,attempt)
 REFERENCES public.dentro_iaia_date_range_checkpoint(run_id,root_id,publication_day,attempt)
)
