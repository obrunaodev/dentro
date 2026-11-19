CREATE TABLE public.dentro_iaia_dossier_extraction_unit (
    content_digest char(64) REFERENCES public.dentro_iaia_dossier_extraction_document(content_digest),
    unit smallint CHECK (unit BETWEEN 1 AND 2000),
    state text NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending','indexed','blank','unsupported','cpu_failed','vision_pending','unresolved')),
    cpu_attempts smallint NOT NULL DEFAULT 0 CHECK (cpu_attempts BETWEEN 0 AND 3),
    vision_attempts smallint NOT NULL DEFAULT 0 CHECK (vision_attempts BETWEEN 0 AND 1),
    lease uuid,
    leased_until timestamptz,
    method text,
    method_version text,
    issue text,
    text_content text CHECK (octet_length(text_content) BETWEEN 1 AND 1048576),
    decision jsonb,
    vision_candidate jsonb,
    PRIMARY KEY (content_digest,unit),
    CHECK ((lease IS NULL) = (leased_until IS NULL)),
    CHECK (state <> 'indexed' OR text_content IS NOT NULL)
)
