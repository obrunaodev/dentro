CREATE TABLE public.dentro_iaia_private_ingest_intent (
 command_id uuid PRIMARY KEY REFERENCES public.dentro_iaia_command_inbox(message_id) DEFERRABLE INITIALLY DEFERRED,
 request_id uuid NOT NULL UNIQUE,
 owner_id uuid NOT NULL,
 object_id varchar(96) NOT NULL,
 generation bigint NOT NULL,
 authorization_revision bigint NOT NULL,
 content_digest char(64) NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
 byte_count integer NOT NULL CHECK (byte_count BETWEEN 1 AND 26214400),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE (owner_id, object_id, generation),
 FOREIGN KEY (owner_id, object_id, generation, authorization_revision)
  REFERENCES public.dentro_iaia_upload_stage(owner_id, object_id, generation, authorization_revision)
)
