CREATE TABLE public.dentro_iaia_geography_snapshot (
 snapshot_digest char(64) PRIMARY KEY CHECK (snapshot_digest ~ '^[a-f0-9]{64}$'),
 first_retrieved_at timestamptz NOT NULL,
 last_retrieved_at timestamptz NOT NULL,
 source_documents jsonb NOT NULL CHECK (jsonb_typeof(source_documents) = 'array'),
 classification jsonb NOT NULL CHECK (jsonb_typeof(classification) = 'object'),
 counts jsonb NOT NULL CHECK (jsonb_typeof(counts) = 'object'),
 imported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (last_retrieved_at >= first_retrieved_at)
)
