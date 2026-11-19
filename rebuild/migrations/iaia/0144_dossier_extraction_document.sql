CREATE TABLE public.dentro_iaia_dossier_extraction_document (
    content_digest char(64) PRIMARY KEY REFERENCES public.dentro_iaia_dossier_body(content_digest),
    format text NOT NULL CHECK (format IN ('pdf','html')),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','ready','unresolved')),
    unit_count smallint CHECK (unit_count BETWEEN 1 AND 2000),
    issue text,
    attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    lease uuid,
    leased_until timestamptz,
    CHECK ((lease IS NULL) = (leased_until IS NULL)),
    CHECK ((state = 'ready') = (unit_count IS NOT NULL))
)
