-- One act of a stored section: INLABS splits a long act into several XML files with the same idMateria.
CREATE TABLE public.dentro_iaia_inlabs_act (
    publication_day date NOT NULL,
    section text NOT NULL,
    id_materia varchar(20) NOT NULL CHECK (id_materia ~ '^[0-9]{1,20}$'),
    edition varchar(16) NOT NULL CHECK (length(edition) >= 1),
    pages integer[] NOT NULL CHECK (cardinality(pages) BETWEEN 1 AND 2000),
    art_type varchar(240),
    issuer text CHECK (issuer IS NULL OR length(issuer) <= 2000),
    heading text CHECK (heading IS NULL OR length(heading) <= 4000),
    text_digest char(64) NOT NULL CHECK (text_digest ~ '^[a-f0-9]{64}$'),
    word_count integer NOT NULL CHECK (word_count >= 0),
    parts jsonb NOT NULL CHECK (jsonb_typeof(parts) = 'array' AND jsonb_array_length(parts) >= 1),
    PRIMARY KEY (publication_day, section, id_materia),
    FOREIGN KEY (publication_day, section) REFERENCES public.dentro_iaia_inlabs_section(publication_day, section)
)
