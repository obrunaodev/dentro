ALTER TABLE public.dentro_app_account
 ADD COLUMN authorization_revision bigint NOT NULL DEFAULT 1
 CHECK (authorization_revision BETWEEN 1 AND 9007199254740991)
