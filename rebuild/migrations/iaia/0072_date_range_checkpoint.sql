CREATE TABLE public.dentro_iaia_date_range_checkpoint (
 run_id char(64) NOT NULL CHECK (run_id ~ '^[0-9a-f]{64}$'),
 root_id varchar(96) NOT NULL CHECK (length(root_id)>0),
 publication_day date NOT NULL,
 attempt smallint NOT NULL CHECK (attempt BETWEEN 1 AND 2),
 input_digest char(64) NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
 receipt_digest char(64) NOT NULL CHECK (receipt_digest ~ '^[0-9a-f]{64}$'),
 payload jsonb NOT NULL CHECK (jsonb_typeof(payload)='object' AND octet_length(payload::text)<=10485760),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (run_id, root_id, publication_day, attempt)
)
