-- Run as the migration owner; runtime login membership is assigned separately.
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='dentro_page_validator') THEN
  CREATE ROLE dentro_page_validator NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
 END IF;
END $$;
REVOKE ALL ON page_validation_decisions, page_validation_selections FROM PUBLIC;
GRANT SELECT, INSERT ON page_validation_decisions TO dentro_page_validator;
GRANT SELECT, INSERT, UPDATE ON page_validation_selections TO dentro_page_validator;
-- Runtime API logins must not own these tables or inherit the migration-owner role.
