-- The history ledger is the only app foundation object; domain tables come later.
COMMENT ON TABLE public.dentro_app_schema_migrations IS
    'Dentro app migration history; immutable version, filename and SHA-256';
