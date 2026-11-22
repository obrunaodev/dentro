CREATE TABLE public.dentro_iaia_official_source_discovery (
    scope text NOT NULL CHECK (length(scope) BETWEEN 5 AND 64),
    kind text NOT NULL CHECK (kind IN ('diario','orgao','banca')),
    requested_on date NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','verified')),
    PRIMARY KEY (scope,kind)
)
