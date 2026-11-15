"""Journal bounded historical conversions independently from immutable planning receipts."""

SCHEMA = '''
CREATE TABLE IF NOT EXISTS observation_storage_conversions (
 migration_id TEXT PRIMARY KEY REFERENCES observation_storage_migrations(id),
 cursor BIGINT NOT NULL DEFAULT 0 CHECK(cursor>=0),
 revision BIGINT NOT NULL DEFAULT 0 CHECK(revision>=0),
 max_attempts INTEGER NOT NULL CHECK(max_attempts BETWEEN 1 AND 3),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS observation_storage_conversion_turns (
 turn_key TEXT PRIMARY KEY CHECK(turn_key ~ '^[a-f0-9]{64}$'),
 migration_id TEXT NOT NULL REFERENCES observation_storage_conversions(migration_id),
 expected_revision BIGINT NOT NULL CHECK(expected_revision>=0),
 result TEXT NOT NULL CHECK(octet_length(result)<=65536),
 UNIQUE(migration_id,expected_revision)
);
CREATE TABLE IF NOT EXISTS observation_storage_conversion_items (
 migration_id TEXT NOT NULL REFERENCES observation_storage_conversions(migration_id),
 observation_id BIGINT NOT NULL REFERENCES source_observations(id),
 attempt INTEGER NOT NULL CHECK(attempt BETWEEN 1 AND 3),
 outcome TEXT NOT NULL CHECK(outcome IN ('converted','unchanged_small','already_converted','raced','unresolved')),
 receipt TEXT NOT NULL CHECK(octet_length(receipt)<=16384),
 PRIMARY KEY(migration_id,observation_id,attempt)
);
CREATE INDEX IF NOT EXISTS observation_conversion_outcome
 ON observation_storage_conversion_items(migration_id,outcome,observation_id);
CREATE OR REPLACE FUNCTION observation_conversion_checkpoint_guard() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 IF NEW.migration_id<>OLD.migration_id OR NEW.max_attempts<>OLD.max_attempts
  OR NEW.cursor<OLD.cursor OR NEW.revision<>OLD.revision+1
  OR NEW.cursor>(SELECT ceiling FROM observation_storage_migrations WHERE id=NEW.migration_id) THEN
  RAISE EXCEPTION 'Observation conversion checkpoint cannot be overwritten'; END IF;
 RETURN NEW;
END $$;
DO $conversion$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgname='observation_conversion_checkpoint_guard'
  AND tgrelid='observation_storage_conversions'::regclass) THEN
  CREATE TRIGGER observation_conversion_checkpoint_guard BEFORE UPDATE ON observation_storage_conversions
   FOR EACH ROW EXECUTE FUNCTION observation_conversion_checkpoint_guard();
  CREATE TRIGGER observation_conversion_turn_immutable BEFORE UPDATE OR DELETE ON observation_storage_conversion_turns
   FOR EACH ROW EXECUTE FUNCTION observation_storage_immutable();
  CREATE TRIGGER observation_conversion_item_immutable BEFORE UPDATE OR DELETE ON observation_storage_conversion_items
   FOR EACH ROW EXECUTE FUNCTION observation_storage_immutable();
 END IF;
 REVOKE ALL ON observation_storage_conversions,observation_storage_conversion_turns,observation_storage_conversion_items FROM PUBLIC;
END $conversion$;
INSERT INTO ingestion_schema_versions VALUES (65,'bounded historical observation conversion journal') ON CONFLICT DO NOTHING;
'''
