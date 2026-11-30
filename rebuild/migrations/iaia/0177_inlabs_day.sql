CREATE TABLE public.dentro_iaia_inlabs_day (
    publication_day date PRIMARY KEY,
    state text NOT NULL CHECK (state IN ('awaiting','incomplete','complete')),
    sections text[] NOT NULL DEFAULT '{}' CHECK (sections <@ ARRAY['DO1','DO2','DO3','DO1E','DO2E','DO3E']),
    attempts integer NOT NULL DEFAULT 1 CHECK (attempts >= 1),
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reason varchar(240)
)
