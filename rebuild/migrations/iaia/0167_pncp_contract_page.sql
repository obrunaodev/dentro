CREATE TABLE public.dentro_iaia_pncp_contract_page (
    publication_day date NOT NULL,
    checked_on date NOT NULL CHECK (publication_day <= checked_on),
    page_number integer NOT NULL CHECK (page_number > 0),
    total_records integer NOT NULL CHECK (total_records >= 0),
    index_url text NOT NULL CHECK (length(index_url) <= 512),
    index_sha256 char(64) NOT NULL CHECK (index_sha256 ~ '^[0-9a-f]{64}$'),
    control_ids text[] NOT NULL CHECK (cardinality(control_ids) <= 500),
    leads jsonb NOT NULL CHECK (jsonb_typeof(leads) = 'array' AND octet_length(leads::text) <= 2097152),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (publication_day,checked_on,page_number)
)
