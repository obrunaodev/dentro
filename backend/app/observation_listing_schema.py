"""Add small generation-bound listing keys without scanning or rewriting observation history."""
SCHEMA = '''
CREATE TABLE IF NOT EXISTS observation_listing_keys (
 observation_id BIGINT NOT NULL REFERENCES source_observations(id),
 storage_generation BIGINT NOT NULL CHECK(storage_generation>=0),
 canonical_policy TEXT NOT NULL,
 original_sha256 TEXT NOT NULL CHECK(original_sha256 ~ '^[a-f0-9]{64}$'),
 original_bytes INTEGER NOT NULL CHECK(original_bytes BETWEEN 1 AND 33554432),
 semantic_sha256 TEXT NOT NULL CHECK(semantic_sha256 ~ '^[a-f0-9]{64}$'),
 PRIMARY KEY(observation_id,storage_generation,canonical_policy)
);
DO $listing$ DECLARE role_name TEXT; BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='observation_listing_key_immutable'
  AND tgrelid='observation_listing_keys'::regclass) THEN
  CREATE TRIGGER observation_listing_key_immutable BEFORE UPDATE OR DELETE ON observation_listing_keys
   FOR EACH ROW EXECUTE FUNCTION observation_storage_immutable();
 END IF;
 REVOKE ALL ON observation_listing_keys FROM PUBLIC;
 FOREACH role_name IN ARRAY ARRAY['dentro_application','dentro_page_validator'] LOOP
  IF to_regrole(role_name) IS NOT NULL THEN
   EXECUTE format('REVOKE ALL ON observation_listing_keys FROM %I',role_name);
   EXECUTE format('GRANT SELECT ON observation_listing_keys TO %I',role_name);
  END IF;
 END LOOP;
END $listing$;
INSERT INTO ingestion_schema_versions VALUES (62,'generation-bound observation listing keys') ON CONFLICT DO NOTHING;
'''
