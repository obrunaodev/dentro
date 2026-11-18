CREATE TABLE public.dentro_iaia_handoff_canonical_issuer (
 binding_id char(64) PRIMARY KEY CHECK (binding_id ~ '^[0-9a-f]{64}$'),
 qualification_id char(64) NOT NULL REFERENCES public.dentro_iaia_handoff_opening_authority(qualification_id),
 institution_id text NOT NULL REFERENCES public.dentro_iaia_institution(institution_id),
 institution_snapshot char(64) NOT NULL REFERENCES public.dentro_iaia_institution_snapshot(snapshot_digest),
 directory_revision char(64) NOT NULL REFERENCES public.dentro_iaia_directory_revision(revision),
 policy jsonb NOT NULL CHECK (jsonb_typeof(policy)='object' AND octet_length(policy::text)<=8192),
 evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence)='object' AND octet_length(evidence::text)<=8192),
 UNIQUE (qualification_id, institution_snapshot, directory_revision)
)
