ALTER TABLE public.dentro_app_private_object
 ADD COLUMN filename varchar(180),
 ADD COLUMN expected_digest char(64) CHECK (expected_digest ~ '^[0-9a-f]{64}$'),
 ADD COLUMN withdrawn_at timestamptz,
 ADD COLUMN purged_at timestamptz,
 ADD CONSTRAINT private_browser_metadata CHECK ((filename IS NULL) = (expected_digest IS NULL)),
 ADD CONSTRAINT private_purge_after_withdrawal CHECK (purged_at IS NULL OR withdrawn_at IS NOT NULL)
