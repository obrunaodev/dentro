CREATE TABLE public.dentro_iaia_official_source_history (
    scope text NOT NULL CHECK (length(scope) BETWEEN 5 AND 64),
    kind text NOT NULL CHECK (kind IN ('diario','orgao','banca')),
    route_key text NOT NULL CHECK (length(route_key) BETWEEN 1 AND 160),
    evidence_sha256 char(64) NOT NULL CHECK (evidence_sha256 ~ '^[0-9a-f]{64}$'),
    observed_on date NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    url text NOT NULL CHECK (length(url) BETWEEN 8 AND 2048),
    evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence)='object' AND octet_length(evidence::text)<=65536),
    PRIMARY KEY (scope,kind,route_key,observed_on,evidence_sha256)
)
