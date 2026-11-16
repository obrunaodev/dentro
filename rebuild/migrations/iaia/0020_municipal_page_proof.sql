CREATE TABLE public.dentro_iaia_municipal_page_proof (
 proof_id char(64) PRIMARY KEY CHECK (proof_id ~ '^[a-f0-9]{64}$'),
 observation_id char(64) NOT NULL REFERENCES public.dentro_iaia_municipal_act_reader(observation_id),
 institution_id text NOT NULL REFERENCES public.dentro_iaia_institution(institution_id),
 act_identifier text NOT NULL CHECK (length(act_identifier) BETWEEN 1 AND 240),
 issuing_authority text NOT NULL CHECK (length(issuing_authority) BETWEEN 1 AND 200),
 publication_date date NOT NULL,
 edition_id integer NOT NULL CHECK (edition_id > 0),
 edition_pdf_digest char(64) NOT NULL CHECK (edition_pdf_digest ~ '^[a-f0-9]{64}$'),
 edition_pdf_size bigint NOT NULL CHECK (edition_pdf_size > 0),
 page_number integer NOT NULL CHECK (page_number > 0),
 page_digest char(64) NOT NULL REFERENCES public.dentro_iaia_institution_document(document_digest),
 page_text text NOT NULL CHECK (length(page_text) BETWEEN 1 AND 20000),
 evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence) = 'object'),
 reviewed_policy_digest char(64) NOT NULL CHECK (reviewed_policy_digest ~ '^[a-f0-9]{64}$'),
 checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE (observation_id,reviewed_policy_digest)
)
