CREATE TABLE public.dentro_iaia_act_scope (
 proof_id char(64) PRIMARY KEY CHECK (proof_id ~ '^[0-9a-f]{64}$'),
 scope_id char(64) NOT NULL CHECK (scope_id ~ '^[0-9a-f]{64}$'),
 document_digest char(64) NOT NULL REFERENCES public.dentro_iaia_public_document_body(content_digest),
 run_id char(64) NOT NULL REFERENCES public.dentro_iaia_native_run(run_id),
 origin_id char(64) NOT NULL REFERENCES public.dentro_iaia_public_document_origin(origin_id),
 native_policy_revision bigint NOT NULL REFERENCES public.dentro_iaia_native_policy(revision),
 first_page integer NOT NULL CHECK (first_page BETWEEN 1 AND 2000),
 last_page integer NOT NULL CHECK (last_page BETWEEN first_page AND least(first_page+7,2000)),
 proof jsonb NOT NULL CHECK (jsonb_typeof(proof)='object' AND octet_length(proof::text)<=32768),
 reviewer varchar(120) NOT NULL CHECK (length(reviewer)>0),
 reason varchar(500) NOT NULL CHECK (length(reason)>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 revoked_at timestamptz,
 revoked_by varchar(120) CHECK (length(revoked_by)>0),
 revocation_reason varchar(500) CHECK (length(revocation_reason)>0),
 UNIQUE (document_digest,first_page,proof_id),
 CHECK ((revoked_at IS NULL)=(revoked_by IS NULL) AND (revoked_at IS NULL)=(revocation_reason IS NULL))
)
