CREATE TABLE public.dentro_iaia_upload_stage (
 owner_id uuid NOT NULL CHECK (owner_id::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
 object_id varchar(96) NOT NULL CHECK (object_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]*$'),
 generation bigint NOT NULL CHECK (generation BETWEEN 1 AND 9007199254740991),
 authorization_revision bigint NOT NULL CHECK (authorization_revision BETWEEN 1 AND 9007199254740991),
 storage_scope varchar(63) NOT NULL CHECK (storage_scope ~ '^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$'),
 storage_key text NOT NULL UNIQUE CHECK (storage_key ~ '^f43-quarantine/[0-9a-f]{32}$'),
 byte_count integer NOT NULL CHECK (byte_count BETWEEN 1 AND 26214400),
 content_digest varchar(64) NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
 state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','quarantined')),
 claimed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 verified_at timestamptz,
 PRIMARY KEY (owner_id, object_id, generation, authorization_revision),
 CHECK ((state = 'quarantined') = (verified_at IS NOT NULL))
)
