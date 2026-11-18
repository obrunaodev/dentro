CREATE TABLE public.dentro_iaia_official_act_contest (
 act_key char(64) PRIMARY KEY CHECK (act_key ~ '^[a-f0-9]{64}$'),
 identity jsonb NOT NULL CHECK (jsonb_typeof(identity)='object' AND octet_length(identity::text)<=1024),
 contest_id uuid NOT NULL,
 first_revision bigint NOT NULL,
 FOREIGN KEY (contest_id,first_revision) REFERENCES public.dentro_iaia_official_act_snapshot(contest_id,revision)
)
