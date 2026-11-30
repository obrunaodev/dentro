CREATE TABLE public.dentro_iaia_inlabs_section (
    publication_day date NOT NULL REFERENCES public.dentro_iaia_inlabs_day(publication_day),
    section text NOT NULL CHECK (section IN ('DO1','DO2','DO3','DO1E','DO2E','DO3E')),
    state text NOT NULL CHECK (state IN ('stored','failed')),
    attempts integer NOT NULL DEFAULT 1 CHECK (attempts >= 1),
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    zip_digest char(64) CHECK (zip_digest ~ '^[a-f0-9]{64}$'),
    act_count integer CHECK (act_count >= 0),
    unparsed jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(unparsed) = 'array' AND octet_length(unparsed::text) <= 65536),
    receipt jsonb CHECK (receipt IS NULL OR (jsonb_typeof(receipt) = 'object' AND octet_length(receipt::text) <= 4096)),
    reason varchar(240),
    PRIMARY KEY (publication_day, section),
    CHECK ((state = 'stored') = (zip_digest IS NOT NULL AND act_count IS NOT NULL AND receipt IS NOT NULL))
)
