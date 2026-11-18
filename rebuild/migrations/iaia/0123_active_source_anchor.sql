CREATE TABLE public.dentro_iaia_active_source_anchor (
 root_id varchar(96) NOT NULL,
 act_key char(64) NOT NULL REFERENCES public.dentro_iaia_official_act_contest(act_key),
 anchor jsonb NOT NULL CHECK(jsonb_typeof(anchor)='object' AND octet_length(anchor::text)<=8192),
 run_id char(64) NOT NULL,
 publication_day date NOT NULL,
 attempt smallint NOT NULL,
 ordinal integer NOT NULL,
 PRIMARY KEY(root_id,act_key),
 FOREIGN KEY(run_id,root_id,publication_day,attempt,ordinal)
 REFERENCES public.dentro_iaia_official_act_intake(run_id,root_id,publication_day,attempt,ordinal)
)
