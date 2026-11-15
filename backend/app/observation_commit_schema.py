"""Add immutable operation receipts and an opt-in canonical-writer commit fence."""

SCHEMA = '''
SELECT set_config('search_path',quote_ident(current_schema())||',pg_catalog,pg_temp',true);
ALTER TABLE worker_jobs ADD COLUMN IF NOT EXISTS observation_operation_epoch TEXT;
CREATE TABLE IF NOT EXISTS observation_write_receipts (
 operation_id TEXT PRIMARY KEY CHECK(operation_id ~ '^[a-f0-9]{64}$'),
 scope_key TEXT NOT NULL CHECK(scope_key ~ '^[a-f0-9]{64}$'),
 source_id TEXT NOT NULL, purpose TEXT NOT NULL,
 descriptor TEXT NOT NULL CHECK(octet_length(descriptor)<=16384),
 run_id BIGINT NOT NULL REFERENCES source_runs(id),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS observation_receipt_scope ON observation_write_receipts(scope_key);
CREATE INDEX IF NOT EXISTS observation_receipt_run ON observation_write_receipts(run_id);
CREATE OR REPLACE FUNCTION observation_receipt_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Observation write receipts are immutable'; END IF;
 IF NOT EXISTS(SELECT 1 FROM source_runs WHERE id=NEW.run_id AND source_id=NEW.source_id FOR SHARE) THEN
  RAISE EXCEPTION 'Observation receipt source does not match its run'; END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION observation_receipt_parent_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF ROW(NEW.source_id,NEW.checked_at) IS DISTINCT FROM ROW(OLD.source_id,OLD.checked_at)
  AND EXISTS(SELECT 1 FROM observation_write_receipts WHERE run_id=OLD.id) THEN
  RAISE EXCEPTION 'Observation receipt event identity is immutable'; END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION observation_writer_commit_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE observed source_observations%ROWTYPE; root observation_snapshots%ROWTYPE; mode TEXT;
 original_hash TEXT; original_size BIGINT;
BEGIN
 SELECT c.mode INTO mode FROM observation_storage_control c WHERE id=1 FOR SHARE;
 IF mode<>'normalized_required' THEN RETURN NULL; END IF;
 SELECT * INTO observed FROM source_observations WHERE id=NEW.id;
 IF NOT FOUND THEN RETURN NULL; END IF;
 IF observed.payload_storage_version=2 THEN
  SELECT * INTO root FROM observation_snapshots WHERE snapshot_id=observed.payload_snapshot_id;
  original_hash:=observed.original_payload_sha256; original_size:=root.original_bytes;
 ELSE
  original_hash:=encode(sha256(convert_to(observed.payload,'UTF8')),'hex');
  original_size:=octet_length(observed.payload);
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(observed.payload::jsonb->'documents')='array'
    THEN observed.payload::jsonb->'documents' ELSE '[]'::jsonb END) doc
    CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(doc->'pages')='array'
      THEN doc->'pages' ELSE '[]'::jsonb END) page
    WHERE jsonb_typeof(page->'text')='string' AND octet_length((page->'text')::text)>=4096)
   OR EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(observed.payload::jsonb->'documents')='array'
    THEN observed.payload::jsonb->'documents' ELSE '[]'::jsonb END) doc
    WHERE jsonb_typeof(doc->'text')='string' AND octet_length((doc->'text')::text)>=4096)
   OR (jsonb_typeof(observed.payload::jsonb->'act_text')='string'
    AND octet_length((observed.payload::jsonb->'act_text')::text)>=4096) THEN
   RAISE EXCEPTION 'Normalized-required mode rejects heavy inline observation writes'; END IF;
 END IF;
 IF NOT EXISTS(SELECT 1 FROM observation_listing_keys k WHERE k.observation_id=observed.id
  AND k.storage_generation=observed.payload_storage_generation AND k.canonical_policy='python-json-sort-v1'
  AND k.original_sha256=original_hash AND k.original_bytes=original_size) THEN
  RAISE EXCEPTION 'Observation writer capability missing: canonical storage evidence required'; END IF;
 RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION observation_writer_commit_guard() FROM PUBLIC;
DO $triggers$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgname='observation_receipt_guard'
  AND tgrelid='observation_write_receipts'::regclass) THEN
  CREATE TRIGGER observation_receipt_guard BEFORE INSERT OR UPDATE OR DELETE ON observation_write_receipts
   FOR EACH ROW EXECUTE FUNCTION observation_receipt_guard();
  CREATE TRIGGER observation_receipt_parent_guard BEFORE UPDATE OF source_id,checked_at ON source_runs
   FOR EACH ROW EXECUTE FUNCTION observation_receipt_parent_guard();
 END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgname='observation_writer_commit_guard'
  AND tgrelid='source_observations'::regclass) THEN
  CREATE CONSTRAINT TRIGGER observation_writer_commit_guard AFTER INSERT OR UPDATE ON source_observations
   DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION observation_writer_commit_guard();
 END IF;
 REVOKE ALL ON observation_write_receipts FROM PUBLIC;
 IF to_regrole('dentro_application') IS NOT NULL THEN
  GRANT SELECT,INSERT ON observation_write_receipts TO dentro_application;
 END IF;
END $triggers$;
INSERT INTO ingestion_schema_versions VALUES (63,'atomic observation operation receipts and writer fence') ON CONFLICT DO NOTHING;
'''
