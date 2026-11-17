CREATE TABLE public.dentro_iaia_native_page_work (
 run_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_run(run_id),
 page integer NOT NULL CHECK (page BETWEEN 1 AND 2000),
 state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','leased','done','failed','blocked','exhausted')),
 lease_token uuid, expires_at timestamptz, attempts integer NOT NULL DEFAULT 0 CHECK (attempts>=0),
 decision_id char(64) REFERENCES public.dentro_iaia_native_decision(decision_id),
 failure jsonb CHECK (jsonb_typeof(failure)='object' AND octet_length(failure::text)<=4096),
 operator_retries integer NOT NULL DEFAULT 0 CHECK (operator_retries>=0), last_retry_reason varchar(500),
 completed_at timestamptz,
 PRIMARY KEY (run_id,page),
 CHECK ((state='leased')=(lease_token IS NOT NULL AND expires_at IS NOT NULL)),
 CHECK ((state='done')=(decision_id IS NOT NULL)),
 CHECK (state NOT IN ('failed','blocked','exhausted') OR failure IS NOT NULL)
)
