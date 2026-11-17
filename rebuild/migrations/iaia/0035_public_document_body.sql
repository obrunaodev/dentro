CREATE TABLE public.dentro_iaia_public_document_body (
 content_digest char(64) PRIMARY KEY CHECK (content_digest ~ '^[a-f0-9]{64}$'),
 storage_bucket varchar(63) NOT NULL CHECK (storage_bucket ~ '^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$'),
 object_key varchar(80) NOT NULL CHECK (object_key = 'sha256/' || content_digest),
 byte_count integer NOT NULL CHECK (byte_count BETWEEN 1 AND 8388608),
 media_type text NOT NULL CHECK (media_type = 'application/pdf'),
 verified_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE (storage_bucket, object_key)
)
