CREATE TABLE public.dentro_iaia_archive_ciga_request (
    started_at timestamptz PRIMARY KEY DEFAULT clock_timestamp(),
    charged_bytes integer NOT NULL CHECK (charged_bytes >= 0),
    http_status smallint CHECK (http_status BETWEEN 100 AND 599),
    resume_after timestamptz
)
