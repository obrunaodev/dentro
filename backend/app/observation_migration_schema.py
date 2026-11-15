"""Keep observation-storage planning separate from legacy resource migration commands."""

SCHEMA = '''
CREATE TABLE IF NOT EXISTS observation_storage_migrations (
 id TEXT PRIMARY KEY CHECK(length(id) BETWEEN 1 AND 240),
 candidate_identity TEXT NOT NULL CHECK(octet_length(candidate_identity)<=4096),
 source_identity TEXT NOT NULL CHECK(length(source_identity) BETWEEN 1 AND 240),
 policy_id TEXT NOT NULL CHECK(policy_id ~ '^[a-f0-9]{64}$'),
 ceiling BIGINT NOT NULL CHECK(ceiling>=0), cursor BIGINT NOT NULL DEFAULT 0,
 revision BIGINT NOT NULL DEFAULT 0 CHECK(revision>=0),
 row_limit INTEGER NOT NULL CHECK(row_limit BETWEEN 1 AND 100),
 byte_limit INTEGER NOT NULL CHECK(byte_limit BETWEEN 1 AND 33554432),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 CHECK(cursor BETWEEN 0 AND ceiling)
);
CREATE TABLE IF NOT EXISTS observation_storage_migration_items (
 migration_id TEXT NOT NULL REFERENCES observation_storage_migrations(id),
 observation_id BIGINT NOT NULL REFERENCES source_observations(id),
 outcome TEXT NOT NULL CHECK(outcome IN ('would_normalize','inline_small','already_normalized','unresolved')),
 receipt TEXT NOT NULL CHECK(octet_length(receipt)<=16384),
 PRIMARY KEY(migration_id,observation_id)
);
CREATE INDEX IF NOT EXISTS observation_migration_outcomes
 ON observation_storage_migration_items(migration_id,outcome,observation_id);
CREATE OR REPLACE FUNCTION observation_migration_identity_guard() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 IF ROW(NEW.id,NEW.candidate_identity,NEW.source_identity,NEW.policy_id,NEW.ceiling,NEW.row_limit,NEW.byte_limit,NEW.created_at)
  IS DISTINCT FROM ROW(OLD.id,OLD.candidate_identity,OLD.source_identity,OLD.policy_id,OLD.ceiling,OLD.row_limit,OLD.byte_limit,OLD.created_at)
  OR NEW.cursor<OLD.cursor OR NEW.revision<>OLD.revision+1 THEN
  RAISE EXCEPTION 'Observation migration identity or checkpoint cannot be overwritten'; END IF;
 RETURN NEW;
END $$;
DO $migration$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgname='observation_migration_identity_guard'
  AND tgrelid='observation_storage_migrations'::regclass) THEN
  CREATE TRIGGER observation_migration_identity_guard BEFORE UPDATE ON observation_storage_migrations
   FOR EACH ROW EXECUTE FUNCTION observation_migration_identity_guard();
  CREATE TRIGGER observation_migration_item_immutable BEFORE UPDATE OR DELETE ON observation_storage_migration_items
   FOR EACH ROW EXECUTE FUNCTION observation_storage_immutable();
 END IF;
 REVOKE ALL ON observation_storage_migrations,observation_storage_migration_items FROM PUBLIC;
END $migration$;
INSERT INTO ingestion_schema_versions VALUES (64,'bounded observation storage migration planning') ON CONFLICT DO NOTHING;
'''
