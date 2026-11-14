"""Add observation content storage without converting or reading historical payloads."""

SCHEMA = '''
CREATE TABLE IF NOT EXISTS observation_storage_policies (
 policy_id TEXT PRIMARY KEY CHECK(policy_id ~ '^[a-f0-9]{64}$'),
 descriptor TEXT NOT NULL CHECK(jsonb_typeof(descriptor::jsonb)='object'),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS observation_text_blobs (
 blob_sha256 TEXT PRIMARY KEY CHECK(blob_sha256 ~ '^[a-f0-9]{64}$'),
 kind TEXT NOT NULL CHECK(kind='json-string-v1'), literal TEXT NOT NULL,
 literal_bytes INTEGER NOT NULL CHECK(literal_bytes BETWEEN 4096 AND 33554432),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 CHECK(octet_length(literal)=literal_bytes AND left(literal,1)='"' AND right(literal,1)='"')
);
CREATE TABLE IF NOT EXISTS observation_snapshots (
 snapshot_id TEXT PRIMARY KEY CHECK(snapshot_id ~ '^[a-f0-9]{64}$'),
 format_version INTEGER NOT NULL CHECK(format_version=2), codec_version INTEGER NOT NULL CHECK(codec_version=1),
 policy_id TEXT NOT NULL REFERENCES observation_storage_policies(policy_id),
 original_sha256 TEXT NOT NULL CHECK(original_sha256 ~ '^[a-f0-9]{64}$'),
 original_bytes INTEGER NOT NULL CHECK(original_bytes BETWEEN 1 AND 33554432),
 template TEXT NOT NULL CHECK(jsonb_typeof(template::jsonb)='object'),
 template_sha256 TEXT NOT NULL CHECK(template_sha256 ~ '^[a-f0-9]{64}$'),
 template_bytes INTEGER NOT NULL CHECK(template_bytes BETWEEN 1 AND 33554432 AND template_bytes=octet_length(template)),
 slot_count INTEGER NOT NULL CHECK(slot_count BETWEEN 1 AND 8192),
 created_xid BIGINT NOT NULL DEFAULT txid_current() CHECK(created_xid>0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(), UNIQUE(policy_id,original_sha256)
);
CREATE TABLE IF NOT EXISTS observation_snapshot_strings (
 snapshot_id TEXT NOT NULL REFERENCES observation_snapshots(snapshot_id),
 ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 0 AND 8191),
 byte_offset INTEGER NOT NULL CHECK(byte_offset>=0),
 json_pointer TEXT NOT NULL CHECK(octet_length(json_pointer) BETWEEN 1 AND 2048),
 blob_sha256 TEXT NOT NULL REFERENCES observation_text_blobs(blob_sha256),
 PRIMARY KEY(snapshot_id,ordinal), UNIQUE(snapshot_id,byte_offset), UNIQUE(snapshot_id,json_pointer)
);
CREATE INDEX IF NOT EXISTS observation_string_blob ON observation_snapshot_strings(blob_sha256);
CREATE TABLE IF NOT EXISTS observation_storage_pins (
 snapshot_id TEXT NOT NULL REFERENCES observation_snapshots(snapshot_id),
 owner_kind TEXT NOT NULL CHECK(length(owner_kind) BETWEEN 1 AND 240),
 owner_id TEXT NOT NULL CHECK(length(owner_id) BETWEEN 1 AND 240),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(snapshot_id,owner_kind,owner_id)
);
CREATE INDEX IF NOT EXISTS observation_pin_owner ON observation_storage_pins(owner_kind,owner_id);
CREATE TABLE IF NOT EXISTS observation_storage_control (
 id INTEGER PRIMARY KEY CHECK(id=1),
 mode TEXT NOT NULL CHECK(mode IN ('inline_only','mixed','normalized_required','rollback_compatible')),
 revision BIGINT NOT NULL CHECK(revision>=0),
 write_policy_id TEXT REFERENCES observation_storage_policies(policy_id),
 required_capability TEXT NOT NULL CHECK(required_capability='observation-storage-v1'),
 receipt TEXT NOT NULL, actor TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 CHECK(mode IN ('inline_only','rollback_compatible') OR write_policy_id IS NOT NULL)
);
INSERT INTO observation_storage_control(id,mode,revision,required_capability,receipt,actor)
 VALUES(1,'inline_only',0,'observation-storage-v1','{}',current_user) ON CONFLICT(id) DO NOTHING;
ALTER TABLE source_observations
 ADD COLUMN IF NOT EXISTS payload_storage_version INTEGER NOT NULL DEFAULT 1,
 ADD COLUMN IF NOT EXISTS payload_storage_policy_id TEXT,
 ADD COLUMN IF NOT EXISTS payload_storage_generation BIGINT NOT NULL DEFAULT 0,
 ADD COLUMN IF NOT EXISTS original_payload_sha256 TEXT,
 ADD COLUMN IF NOT EXISTS payload_projection_sha256 TEXT,
 ADD COLUMN IF NOT EXISTS payload_snapshot_id TEXT;
CREATE INDEX IF NOT EXISTS observation_snapshot_binding ON source_observations(payload_snapshot_id)
 WHERE payload_snapshot_id IS NOT NULL;
DO $constraints$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='observation_storage_binding_shape'
  AND conrelid='source_observations'::regclass) THEN
  ALTER TABLE source_observations ADD CONSTRAINT observation_storage_binding_shape CHECK(
   payload_storage_generation>=0 AND payload_storage_version IN (1,2)
   AND (original_payload_sha256 IS NULL OR original_payload_sha256 ~ '^[a-f0-9]{64}$')
   AND (payload_projection_sha256 IS NULL OR payload_projection_sha256 ~ '^[a-f0-9]{64}$')
   AND ((payload_storage_version=1 AND payload_snapshot_id IS NULL)
    OR (payload_storage_version=2 AND payload_snapshot_id IS NOT NULL
     AND payload_storage_policy_id IS NOT NULL AND original_payload_sha256 IS NOT NULL
     AND payload_projection_sha256 IS NOT NULL))) NOT VALID;
  ALTER TABLE source_observations ADD CONSTRAINT observation_storage_snapshot_fk
   FOREIGN KEY(payload_snapshot_id) REFERENCES observation_snapshots(snapshot_id) NOT VALID;
  ALTER TABLE source_observations ADD CONSTRAINT observation_storage_policy_fk
   FOREIGN KEY(payload_storage_policy_id) REFERENCES observation_storage_policies(policy_id) NOT VALID;
 END IF;
END $constraints$;
INSERT INTO ingestion_schema_versions VALUES (61,'immutable observation content storage') ON CONFLICT DO NOTHING;
'''

POSTGRES = '''
CREATE OR REPLACE FUNCTION observation_storage_immutable() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $body$
BEGIN
 RAISE EXCEPTION 'Observation content is immutable';
END $body$;

CREATE OR REPLACE FUNCTION observation_storage_slot_insert() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $body$
DECLARE root observation_snapshots%ROWTYPE;
BEGIN
 SELECT * INTO root FROM observation_snapshots WHERE snapshot_id=NEW.snapshot_id;
 IF NOT FOUND OR root.created_xid<>txid_current() THEN
  RAISE EXCEPTION 'Slots must be inserted with their new snapshot';
 END IF;
 IF NEW.ordinal>=root.slot_count OR NEW.byte_offset>root.template_bytes-4 THEN
  RAISE EXCEPTION 'Slot exceeds its declared snapshot';
 END IF;
 RETURN NEW;
END $body$;

CREATE OR REPLACE FUNCTION observation_storage_complete() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $body$
DECLARE actual BIGINT; first_slot INTEGER; last_slot INTEGER; restored BIGINT;
 template_data BYTEA := convert_to(NEW.template,'UTF8'); template_json JSONB := NEW.template::jsonb;
BEGIN
 SELECT count(*),min(s.ordinal),max(s.ordinal),NEW.template_bytes+coalesce(sum(b.literal_bytes-4),0)
 INTO actual,first_slot,last_slot,restored FROM observation_snapshot_strings s
 JOIN observation_text_blobs b USING(blob_sha256) WHERE s.snapshot_id=NEW.snapshot_id;
 IF actual<>NEW.slot_count OR first_slot<>0 OR last_slot<>NEW.slot_count-1 OR restored<>NEW.original_bytes THEN
  RAISE EXCEPTION 'Snapshot manifest is incomplete or has inconsistent lengths';
 END IF;
 IF EXISTS (SELECT 1 FROM (
  SELECT s.*,lag(byte_offset) OVER(ORDER BY ordinal) AS previous_offset
  FROM observation_snapshot_strings s WHERE snapshot_id=NEW.snapshot_id) slots
  WHERE byte_offset<previous_offset+4
   OR substring(template_data FROM byte_offset+1 FOR 4)<>convert_to('null','UTF8')
   OR NOT (json_pointer ~ '^/act_text$|^/documents/(0|[1-9][0-9]*)/text$|^/documents/(0|[1-9][0-9]*)/pages/(0|[1-9][0-9]*)/text$')
   OR (template_json #> string_to_array(substring(json_pointer FROM 2),'/')) IS DISTINCT FROM 'null'::jsonb
   OR (json_pointer LIKE '/documents/%' AND jsonb_typeof(template_json->'documents') IS DISTINCT FROM 'array')
   OR (json_pointer LIKE '/documents/%/pages/%' AND jsonb_typeof(template_json #>
       ARRAY['documents',split_part(json_pointer,'/',3),'pages']) IS DISTINCT FROM 'array')) THEN
  RAISE EXCEPTION 'Snapshot slots do not match its template';
 END IF;
 RETURN NULL;
END $body$;

CREATE OR REPLACE FUNCTION observation_storage_binding() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $body$
DECLARE root observation_snapshots%ROWTYPE; control observation_storage_control%ROWTYPE;
 changed BOOLEAN; binding_changed BOOLEAN;
BEGIN
 IF TG_OP='UPDATE' AND (NEW.id<>OLD.id OR NEW.run_id<>OLD.run_id) THEN
  RAISE EXCEPTION 'Observation storage cannot change event identity';
 END IF;
 binding_changed := TG_OP='INSERT';
 IF TG_OP='UPDATE' THEN
  binding_changed := ROW(NEW.payload_storage_version,NEW.payload_storage_policy_id,NEW.original_payload_sha256,
   NEW.payload_projection_sha256,NEW.payload_snapshot_id,convert_to(NEW.payload,'UTF8'))
   IS DISTINCT FROM ROW(OLD.payload_storage_version,OLD.payload_storage_policy_id,OLD.original_payload_sha256,
   OLD.payload_projection_sha256,OLD.payload_snapshot_id,convert_to(OLD.payload,'UTF8'));
 END IF;
 IF binding_changed AND current_user IN ('dentro_application','dentro_page_validator')
  AND (NEW.payload_storage_version=2 OR (TG_OP='UPDATE' AND OLD.payload_storage_version=2)) THEN
  RAISE EXCEPTION 'Referenced observation writes are not enabled for this writer';
 END IF;
 IF NEW.payload_storage_version=2 AND binding_changed THEN
  SELECT * INTO control FROM observation_storage_control WHERE id=1;
  IF NOT FOUND OR control.mode NOT IN ('mixed','normalized_required') THEN
   RAISE EXCEPTION 'Referenced observation writes are not enabled for this writer';
  END IF;
  SELECT * INTO root FROM observation_snapshots WHERE snapshot_id=NEW.payload_snapshot_id;
  IF NOT FOUND OR ROW(root.policy_id,root.original_sha256,root.template_sha256,convert_to(root.template,'UTF8'))
   IS DISTINCT FROM ROW(NEW.payload_storage_policy_id,NEW.original_payload_sha256,
    NEW.payload_projection_sha256,convert_to(NEW.payload,'UTF8')) THEN
   RAISE EXCEPTION 'Observation binding does not match its snapshot';
  END IF;
  IF NEW.payload_storage_policy_id IS DISTINCT FROM control.write_policy_id THEN
   RAISE EXCEPTION 'Observation write policy changed';
  END IF;
 END IF;
 IF NEW.payload_storage_version=1 AND binding_changed THEN
  NEW.payload_storage_policy_id:=NULL; NEW.original_payload_sha256:=NULL; NEW.payload_projection_sha256:=NULL;
 END IF;
 IF TG_OP='INSERT' THEN
  NEW.payload_storage_generation:=CASE WHEN NEW.payload_storage_version=2 THEN 1 ELSE 0 END;
 ELSE
  NEW.payload_storage_generation:=OLD.payload_storage_generation+CASE WHEN binding_changed THEN 1 ELSE 0 END;
 END IF;
 RETURN NEW;
END $body$;

DO $triggers$ DECLARE table_name TEXT; role_name TEXT; BEGIN
 FOREACH table_name IN ARRAY ARRAY['observation_storage_policies','observation_text_blobs',
   'observation_snapshots','observation_snapshot_strings'] LOOP
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='observation_content_immutable'
   AND tgrelid=to_regclass(table_name)) THEN
   EXECUTE format('CREATE TRIGGER observation_content_immutable BEFORE UPDATE OR DELETE ON %I
    FOR EACH ROW EXECUTE FUNCTION observation_storage_immutable()',table_name);
  END IF;
 END LOOP;
 IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='observation_storage_slot_insert'
  AND tgrelid='observation_snapshot_strings'::regclass) THEN
  CREATE TRIGGER observation_storage_slot_insert BEFORE INSERT ON observation_snapshot_strings
   FOR EACH ROW EXECUTE FUNCTION observation_storage_slot_insert();
  CREATE CONSTRAINT TRIGGER observation_storage_complete AFTER INSERT ON observation_snapshots
   DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION observation_storage_complete();
  CREATE TRIGGER observation_storage_binding BEFORE INSERT OR UPDATE ON source_observations
   FOR EACH ROW EXECUTE FUNCTION observation_storage_binding();
 END IF;
 REVOKE ALL ON observation_storage_policies,observation_text_blobs,observation_snapshots,
  observation_snapshot_strings,observation_storage_pins,observation_storage_control FROM PUBLIC;
 FOREACH role_name IN ARRAY ARRAY['dentro_application','dentro_page_validator'] LOOP
  IF to_regrole(role_name) IS NOT NULL THEN
   EXECUTE format('REVOKE ALL ON observation_storage_policies,observation_text_blobs,observation_snapshots,
    observation_snapshot_strings,observation_storage_pins,observation_storage_control FROM %I',role_name);
   EXECUTE format('GRANT SELECT ON observation_storage_policies,observation_text_blobs,observation_snapshots,
    observation_snapshot_strings,observation_storage_pins,observation_storage_control TO %I',role_name);
  END IF;
 END LOOP;
END $triggers$;
'''
