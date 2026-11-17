CREATE TABLE public.dentro_app_private_object (
 owner_id uuid NOT NULL,
 object_id varchar(96) NOT NULL CHECK (object_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]*$'),
 generation bigint NOT NULL CHECK (generation BETWEEN 1 AND 9007199254740991),
 authorization_revision bigint NOT NULL CHECK (authorization_revision BETWEEN 1 AND 9007199254740991),
 command_id uuid NOT NULL UNIQUE,
 content_digest char(64) CHECK (content_digest ~ '^[0-9a-f]{64}$'),
 byte_count integer CHECK (byte_count BETWEEN 1 AND 26214400),
 ready_message_id uuid UNIQUE REFERENCES public.dentro_app_transfer_inbox(message_id) DEFERRABLE INITIALLY DEFERRED,
 PRIMARY KEY (owner_id, object_id, generation),
 FOREIGN KEY (owner_id, command_id) REFERENCES public.dentro_app_work_reservation(owner_id, dispatch_id),
 CHECK ((content_digest IS NULL) = (byte_count IS NULL)),
 CHECK (ready_message_id IS NULL OR content_digest IS NOT NULL)
)
