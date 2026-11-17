CREATE TABLE public.dentro_iaia_native_copy_qualification (
 qualification_id char(64) PRIMARY KEY CHECK (qualification_id ~ '^[a-f0-9]{64}$'),
 scan_run_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_run(run_id),
 scan_ocr_id char(64) NOT NULL REFERENCES public.dentro_iaia_ocr_candidate(candidate_id),
 copy_run_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_run(run_id),
 copy_native_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_candidate(candidate_id),
 scan_page integer NOT NULL CHECK (scan_page BETWEEN 1 AND 2000),
 copy_page integer NOT NULL CHECK (copy_page BETWEEN 1 AND 2000),
 payload jsonb NOT NULL CHECK (jsonb_typeof(payload)='object' AND octet_length(payload::text)<=65536),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 revoked_at timestamptz,
 revocation_reason varchar(500),
 CHECK ((revoked_at IS NULL)=(revocation_reason IS NULL))
)
