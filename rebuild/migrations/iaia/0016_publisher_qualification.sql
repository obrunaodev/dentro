CREATE TABLE public.dentro_iaia_publisher_relationship (
 relationship_id char(64) PRIMARY KEY CHECK (relationship_id ~ '^[a-f0-9]{64}$'),
 institution_id text NOT NULL REFERENCES public.dentro_iaia_institution(institution_id),
 publisher_key text NOT NULL CHECK (publisher_key ~ '^[a-z][a-z0-9-]{0,79}$'),
 publisher_name text NOT NULL CHECK (length(publisher_name) BETWEEN 1 AND 200),
 publisher_url text NOT NULL CHECK (length(publisher_url) BETWEEN 1 AND 2048),
 act_scope text NOT NULL CHECK (length(act_scope) BETWEEN 1 AND 500),
 effective_from date NOT NULL,
 effective_until date,
 authority_evidence_digest char(64) NOT NULL REFERENCES public.dentro_iaia_institution_document(document_digest),
 authority_evidence jsonb NOT NULL CHECK (jsonb_typeof(authority_evidence) = 'object'),
 directory_scope_key text NOT NULL,
 directory_revision char(64) NOT NULL,
 directory_native_id text NOT NULL,
 reviewed_policy_digest char(64) NOT NULL CHECK (reviewed_policy_digest ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY (directory_scope_key, directory_revision) REFERENCES public.dentro_iaia_directory_revision(scope_key,revision),
 FOREIGN KEY (directory_revision,directory_native_id) REFERENCES public.dentro_iaia_directory_member(revision,native_id),
 CHECK (effective_until IS NULL OR effective_until >= effective_from),
 CHECK (length(directory_scope_key) BETWEEN 1 AND 80)
)

