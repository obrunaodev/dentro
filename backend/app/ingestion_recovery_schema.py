"""Add durable recovery accounting without changing original discovery budgets."""

SCHEMA = '''
INSERT INTO ingestion_schema_versions VALUES (40,'bounded archived inspection recovery') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ingestion_recovery_allowances (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL, record_key TEXT NOT NULL,
    record_revision BIGINT NOT NULL, policy INTEGER NOT NULL,
    input_key TEXT NOT NULL DEFAULT '',
    seconds INTEGER NOT NULL DEFAULT 0 CHECK(seconds>=0 AND seconds<=120),
    fetches INTEGER NOT NULL DEFAULT 0 CHECK(fetches>=0 AND fetches<=2),
    original_budget TEXT NOT NULL, updated_at BIGINT NOT NULL,
    UNIQUE(source_id,record_key,record_revision,policy,input_key)
);
CREATE TABLE IF NOT EXISTS ingestion_preview_fetches (
    resource_key TEXT PRIMARY KEY REFERENCES linked_resources(resource_key),
    owner TEXT, lease_until BIGINT NOT NULL DEFAULT 0,
    document TEXT, fetched_at BIGINT NOT NULL DEFAULT 0
);
'''
