ALTER TABLE public.dentro_iaia_upload_stage
 ADD COLUMN retry_id uuid UNIQUE
  CHECK (retry_id::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
 ADD COLUMN retry_expires_at timestamptz,
 ADD CONSTRAINT dentro_iaia_upload_stage_retry_pair CHECK ((retry_id IS NULL) = (retry_expires_at IS NULL))
