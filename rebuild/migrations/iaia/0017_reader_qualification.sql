CREATE TABLE public.dentro_iaia_reader_qualification (
 qualification_id char(64) PRIMARY KEY CHECK (qualification_id ~ '^[a-f0-9]{64}$'),
 relationship_id char(64) NOT NULL REFERENCES public.dentro_iaia_publisher_relationship(relationship_id),
 issuing_authority text NOT NULL CHECK (length(issuing_authority) BETWEEN 1 AND 200),
 act_identifier text NOT NULL CHECK (length(act_identifier) BETWEEN 1 AND 200),
 act_date date NOT NULL,
 publication_date date NOT NULL,
 gazette_name text NOT NULL CHECK (length(gazette_name) BETWEEN 1 AND 200),
 section text NOT NULL CHECK (length(section) BETWEEN 1 AND 80),
 page integer NOT NULL CHECK (page > 0),
 page_digest char(64) NOT NULL REFERENCES public.dentro_iaia_institution_document(document_digest),
 evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence) = 'object'),
 qualification_kind text NOT NULL CHECK (qualification_kind = 'exact_issue'),
 observed_from date NOT NULL,
 observed_until date NOT NULL,
 checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (observed_from = observed_until),
 UNIQUE (relationship_id,act_identifier,act_date,publication_date,section,page,page_digest)
)
