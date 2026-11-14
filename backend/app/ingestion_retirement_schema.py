"""Owner-only proof-bound retirement plans and addressable per-candidate outcomes."""
SCHEMA='''
CREATE TABLE IF NOT EXISTS ingestion_retirement_bindings (
 migration_id TEXT PRIMARY KEY REFERENCES ingestion_migrations(id),
 format_version INTEGER NOT NULL CHECK(format_version=2),
 manifest_id TEXT NOT NULL REFERENCES ingestion_registered_manifests(id), registration_identity TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_retirement_members (
 migration_id TEXT NOT NULL REFERENCES ingestion_retirement_bindings(migration_id), candidate_id TEXT NOT NULL,
 representative_id TEXT, kind TEXT NOT NULL, original_identity TEXT NOT NULL, representative_identity TEXT,
 outcome TEXT NOT NULL CHECK(outcome IN ('pending','deferred','retired')), receipt TEXT NOT NULL,
 updated_at BIGINT NOT NULL, PRIMARY KEY(migration_id,candidate_id)
);
CREATE INDEX IF NOT EXISTS ingestion_retirement_pending ON ingestion_retirement_members(migration_id,outcome,candidate_id);
CREATE INDEX IF NOT EXISTS ingestion_retirement_representative ON ingestion_retirement_members(representative_id);
INSERT INTO ingestion_schema_versions VALUES (60,'proof-gated atomic retirement') ON CONFLICT DO NOTHING;
'''
POSTGRES='''
DO $retirement$ DECLARE role_name TEXT; BEGIN
 REVOKE ALL ON ingestion_retirement_bindings,ingestion_retirement_members,ingestion_retired_jobs,ingestion_retirement_plans FROM PUBLIC;
 FOREACH role_name IN ARRAY ARRAY['dentro_application','dentro_page_validator'] LOOP
  IF to_regrole(role_name) IS NOT NULL THEN
   EXECUTE format('REVOKE ALL ON ingestion_retirement_bindings,ingestion_retirement_members,ingestion_retired_jobs,ingestion_retirement_plans FROM %I',role_name);
   EXECUTE format('GRANT SELECT ON ingestion_retirement_bindings,ingestion_retirement_members,ingestion_retired_jobs,ingestion_retirement_plans TO %I',role_name);
  END IF;
 END LOOP;
END $retirement$;
'''
