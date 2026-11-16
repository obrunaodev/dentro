CREATE TABLE public.dentro_iaia_institution_snapshot (
 snapshot_digest char(64) PRIMARY KEY CHECK (snapshot_digest ~ '^[a-f0-9]{64}$'),
 registry jsonb NOT NULL CHECK (jsonb_typeof(registry) = 'object'),
 source_documents jsonb NOT NULL CHECK (jsonb_typeof(source_documents) = 'array'),
 first_retrieved_at timestamptz NOT NULL,
 last_retrieved_at timestamptz NOT NULL,
 imported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (last_retrieved_at >= first_retrieved_at)
)
