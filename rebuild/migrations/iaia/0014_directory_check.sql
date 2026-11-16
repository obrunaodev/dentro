CREATE TABLE public.dentro_iaia_directory_check (
 check_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 scope_key text NOT NULL CHECK (length(scope_key) BETWEEN 1 AND 80),
 revision char(64),
 document_digest char(64) REFERENCES public.dentro_iaia_institution_document(document_digest),
 policy_digest char(64) NOT NULL CHECK (policy_digest ~ '^[a-f0-9]{64}$'),
 metadata jsonb NOT NULL CHECK (jsonb_typeof(metadata) = 'object'),
 started_at timestamptz NOT NULL,
 retrieved_at timestamptz NOT NULL CHECK (retrieved_at >= started_at),
 outcome text NOT NULL CHECK (outcome IN ('observed','unresolved')),
 issue text,
 checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY (scope_key, revision) REFERENCES public.dentro_iaia_directory_revision(scope_key, revision),
 CHECK ((outcome='observed' AND revision IS NOT NULL AND document_digest IS NOT NULL AND issue IS NULL)
     OR (outcome='unresolved' AND revision IS NULL AND issue IS NOT NULL AND length(issue) BETWEEN 1 AND 240))
)
