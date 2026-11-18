CREATE TABLE public.dentro_iaia_handoff_amendment_act (
 institution_id text NOT NULL,
 sei_document text NOT NULL CHECK (sei_document ~ '^[1-9][0-9]{5,19}$'),
 act_id uuid NOT NULL UNIQUE,
 contest_id uuid NOT NULL,
 identity jsonb NOT NULL CHECK (jsonb_typeof(identity)='object' AND octet_length(identity::text)<=2048),
 PRIMARY KEY (institution_id, sei_document)
)
