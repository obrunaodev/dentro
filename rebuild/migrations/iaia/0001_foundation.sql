-- The history ledger is the only iaia foundation object; domain tables come later.
COMMENT ON TABLE public.dentro_iaia_schema_migrations IS
    'Dentro iaia migration history; immutable version, filename and SHA-256';
