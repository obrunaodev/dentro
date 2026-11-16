CREATE TABLE public.dentro_iaia_institution_document (
 document_digest char(64) PRIMARY KEY CHECK (document_digest ~ '^[a-f0-9]{64}$'),
 raw_body bytea NOT NULL CHECK (octet_length(raw_body) BETWEEN 1 AND 3145728),
 stored_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
