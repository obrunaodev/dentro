CREATE TABLE public.dentro_iaia_directory_revision (
 revision char(64) PRIMARY KEY CHECK (revision ~ '^[a-f0-9]{64}$'),
 scope_key text NOT NULL CHECK (length(scope_key) BETWEEN 1 AND 80),
 geography_id text REFERENCES public.dentro_iaia_geography(geography_id),
 policy jsonb NOT NULL CHECK (jsonb_typeof(policy) = 'object'),
 UNIQUE (scope_key, revision)
)
