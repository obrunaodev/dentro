CREATE TABLE public.dentro_iaia_notice_event_recheck (
    root_id varchar(96) NOT NULL,
    contest_id uuid NOT NULL,
    event_url text NOT NULL CHECK (length(event_url) BETWEEN 1 AND 2048),
    anchor jsonb NOT NULL CHECK (jsonb_typeof(anchor)='object' AND octet_length(anchor::text)<=16384),
    last_attempt date,
    last_verified date,
    receipt jsonb,
    discovered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (root_id,contest_id,event_url)
)
