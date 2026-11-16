CREATE TABLE public.dentro_iaia_directory_member (
 revision char(64) NOT NULL REFERENCES public.dentro_iaia_directory_revision(revision),
 institution_id text NOT NULL CHECK (institution_id ~ '^institution:[a-f0-9]{64}$'),
 native_id text NOT NULL CHECK (length(native_id) BETWEEN 1 AND 400),
 name text NOT NULL CHECK (length(name) BETWEEN 1 AND 400),
 source_group text NOT NULL CHECK (length(source_group) BETWEEN 1 AND 240),
 families text[] NOT NULL CHECK (cardinality(families) BETWEEN 1 AND 10),
 PRIMARY KEY (revision, institution_id),
 UNIQUE (revision, native_id)
)
