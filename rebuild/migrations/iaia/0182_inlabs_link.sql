-- One DOU listing row (portal publication ID) and the INLABS act it is, when exactly one act matches.
CREATE TABLE public.dentro_iaia_inlabs_link (
    publication_day date NOT NULL,
    publication_id varchar(20) NOT NULL CHECK (publication_id ~ '^[0-9]{1,20}$'),
    state text NOT NULL CHECK (state IN ('linked','ambiguous','unmatched')),
    method text CHECK (method IN ('heading','type_issuer','excerpt')),
    section text,
    id_materia varchar(20),
    candidates integer NOT NULL CHECK (candidates >= 0),
    attempts integer NOT NULL DEFAULT 1 CHECK (attempts >= 1),
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (publication_day, publication_id),
    FOREIGN KEY (publication_day, section, id_materia)
        REFERENCES public.dentro_iaia_inlabs_act(publication_day, section, id_materia),
    CHECK ((state = 'linked') = (method IS NOT NULL AND section IS NOT NULL AND id_materia IS NOT NULL))
)
