CREATE TABLE public.dentro_iaia_official_publisher (
    url text PRIMARY KEY CHECK (length(url) BETWEEN 8 AND 2048),
    first_verified timestamptz NOT NULL DEFAULT clock_timestamp()
)
