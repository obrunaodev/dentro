CREATE TABLE public.dentro_iaia_handoff_offering (
 contest_id uuid NOT NULL,
 role_code integer NOT NULL CHECK (role_code BETWEEN 1 AND 99999),
 offering_id uuid NOT NULL UNIQUE,
 designation jsonb NOT NULL CHECK (jsonb_typeof(designation)='object' AND octet_length(designation::text)<=2048),
 PRIMARY KEY (contest_id, role_code)
)
