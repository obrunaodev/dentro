CREATE TABLE public.dentro_iaia_member_channel_registry (
 root_id varchar(96) NOT NULL,
 observation_day date NOT NULL,
 roster_run char(64) NOT NULL CHECK (roster_run ~ '^[0-9a-f]{64}$'),
 roster_attempt smallint NOT NULL CHECK (roster_attempt BETWEEN 1 AND 2),
 roster_receipt char(64) NOT NULL CHECK (roster_receipt ~ '^[0-9a-f]{64}$'),
 snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot)='object' AND octet_length(snapshot::text)<=262144),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (root_id, observation_day, roster_run, roster_attempt),
 FOREIGN KEY (roster_run, root_id, observation_day, roster_attempt)
 REFERENCES public.dentro_iaia_date_range_checkpoint (run_id, root_id, publication_day, attempt)
)
