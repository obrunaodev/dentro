"""Preserve independent, immutable rollback checkpoints without deleting conversion evidence."""
import hashlib

_CONTROL_LOCK = int.from_bytes(hashlib.sha256(
    b'dentro:observation-storage-lock:v1\0control\0singleton').digest()[:8], 'big', signed=True)

SCHEMA = '''
CREATE TABLE IF NOT EXISTS observation_storage_reversals (
 migration_id TEXT PRIMARY KEY REFERENCES observation_storage_conversions(migration_id),
 cursor BIGINT NOT NULL DEFAULT 0 CHECK(cursor>=0),
 revision BIGINT NOT NULL DEFAULT 0 CHECK(revision>=0),
 max_attempts INTEGER NOT NULL CHECK(max_attempts BETWEEN 1 AND 3),
 conversion_revision BIGINT NOT NULL CHECK(conversion_revision>=0),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS observation_storage_reverse_turns (
 turn_key TEXT PRIMARY KEY CHECK(turn_key ~ '^[a-f0-9]{64}$'),
 migration_id TEXT NOT NULL REFERENCES observation_storage_reversals(migration_id),
 expected_revision BIGINT NOT NULL CHECK(expected_revision>=0),
 result TEXT NOT NULL CHECK(octet_length(result)<=65536), UNIQUE(migration_id,expected_revision)
);
CREATE TABLE IF NOT EXISTS observation_storage_reverse_items (
 migration_id TEXT NOT NULL REFERENCES observation_storage_reversals(migration_id),
 observation_id BIGINT NOT NULL REFERENCES source_observations(id),
 attempt INTEGER NOT NULL CHECK(attempt BETWEEN 1 AND 3),
 outcome TEXT NOT NULL CHECK(outcome IN ('restored','unchanged_inline','raced','unresolved')),
 receipt TEXT NOT NULL CHECK(octet_length(receipt)<=16384), PRIMARY KEY(migration_id,observation_id,attempt)
);
CREATE INDEX IF NOT EXISTS observation_reverse_outcome
 ON observation_storage_reverse_items(migration_id,outcome,observation_id);
CREATE OR REPLACE FUNCTION observation_reverse_checkpoint_guard() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 IF ROW(NEW.migration_id,NEW.max_attempts,NEW.conversion_revision)
  IS DISTINCT FROM ROW(OLD.migration_id,OLD.max_attempts,OLD.conversion_revision)
  OR NEW.cursor<OLD.cursor OR NEW.revision<>OLD.revision+1
  OR NEW.cursor>(SELECT ceiling FROM observation_storage_migrations WHERE id=NEW.migration_id) THEN
  RAISE EXCEPTION 'Observation rollback checkpoint cannot be overwritten'; END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION observation_rollback_mode_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$ BEGIN
 IF NEW.mode='inline_only' THEN
  IF NOT pg_try_advisory_xact_lock(__CONTROL_LOCK__) THEN
   RAISE EXCEPTION 'Content writers are active; cannot downgrade storage mode'; END IF;
  IF EXISTS(SELECT 1 FROM source_observations WHERE payload_snapshot_id IS NOT NULL) THEN
   RAISE EXCEPTION 'Referenced observations remain; inline-only downgrade is blocked'; END IF;
 END IF;
 RETURN NEW;
END $$;
DO $reverse$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgname='observation_reverse_checkpoint_guard'
  AND tgrelid='observation_storage_reversals'::regclass) THEN
  CREATE TRIGGER observation_reverse_checkpoint_guard BEFORE UPDATE ON observation_storage_reversals
   FOR EACH ROW EXECUTE FUNCTION observation_reverse_checkpoint_guard();
  CREATE TRIGGER observation_reverse_turn_immutable BEFORE UPDATE OR DELETE ON observation_storage_reverse_turns
   FOR EACH ROW EXECUTE FUNCTION observation_storage_immutable();
  CREATE TRIGGER observation_reverse_item_immutable BEFORE UPDATE OR DELETE ON observation_storage_reverse_items
   FOR EACH ROW EXECUTE FUNCTION observation_storage_immutable();
  CREATE TRIGGER observation_rollback_mode_guard BEFORE UPDATE ON observation_storage_control
   FOR EACH ROW EXECUTE FUNCTION observation_rollback_mode_guard();
 END IF;
 REVOKE ALL ON observation_storage_reversals,observation_storage_reverse_turns,observation_storage_reverse_items FROM PUBLIC;
END $reverse$;
INSERT INTO ingestion_schema_versions VALUES (66,'pinned observation storage reverse conversion') ON CONFLICT DO NOTHING;
'''.replace('__CONTROL_LOCK__', str(_CONTROL_LOCK))
