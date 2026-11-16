CREATE TABLE public.dentro_iaia_event_route_source (
 check_id char(64) NOT NULL REFERENCES public.dentro_iaia_event_route_check(check_id),
 source_key text NOT NULL CHECK (length(source_key) BETWEEN 1 AND 41),
 document_digest char(64) NOT NULL REFERENCES public.dentro_iaia_institution_document(document_digest),
 observation jsonb NOT NULL CHECK (jsonb_typeof(observation) = 'object'),
 PRIMARY KEY(check_id,source_key)
)
