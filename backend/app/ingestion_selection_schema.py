"""Owner-registered manifest identities and non-authorizing retirement selections."""
SCHEMA = '''
CREATE TABLE IF NOT EXISTS ingestion_registered_manifests (
 id TEXT PRIMARY KEY, format_version INTEGER NOT NULL, digest TEXT NOT NULL,
 snapshot_id TEXT NOT NULL, source_snapshot TEXT NOT NULL, upper_id TEXT NOT NULL,
 artifact_path TEXT NOT NULL, candidates TEXT NOT NULL, registered_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_retirement_selections (
 id TEXT PRIMARY KEY, manifest_id TEXT NOT NULL REFERENCES ingestion_registered_manifests(id),
 candidate_id TEXT NOT NULL, proof_revision INTEGER NOT NULL,
 disposition TEXT NOT NULL CHECK(disposition IN ('replacement_required','replacement_proven','deferred')),
 receipt TEXT NOT NULL, created_at BIGINT NOT NULL
);
INSERT INTO ingestion_schema_versions VALUES (58,'authenticated frozen retirement selections') ON CONFLICT DO NOTHING;
'''

POSTGRES = '''
DO $security$ DECLARE role_name TEXT; BEGIN
 REVOKE ALL ON ingestion_registered_manifests,ingestion_retirement_selections FROM PUBLIC;
 FOREACH role_name IN ARRAY ARRAY['dentro_application','dentro_page_validator'] LOOP
  IF to_regrole(role_name) IS NOT NULL THEN
   EXECUTE format('REVOKE ALL ON ingestion_registered_manifests,ingestion_retirement_selections FROM %I',role_name);
   EXECUTE format('GRANT SELECT ON ingestion_registered_manifests,ingestion_retirement_selections TO %I',role_name);
  END IF;
 END LOOP;
END $security$;
'''
