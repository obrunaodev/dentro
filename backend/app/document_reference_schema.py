"""Index exact observed document identities without copying their payloads or backfilling history."""

SCHEMA = '''
CREATE TABLE IF NOT EXISTS source_document_references (
    digest TEXT NOT NULL CHECK(length(digest)=64 AND ltrim(digest,'0123456789abcdef')=''),
    observation_id BIGINT NOT NULL, source_id TEXT NOT NULL, document_url TEXT NOT NULL CHECK(length(document_url)>0),
    PRIMARY KEY(digest,observation_id,document_url)
);
CREATE INDEX IF NOT EXISTS source_document_reference_observation ON source_document_references(observation_id);
INSERT INTO ingestion_schema_versions VALUES (57,'exact observation document references') ON CONFLICT DO NOTHING;
'''

_SQLITE_DOCUMENTS = """json_each(CASE WHEN json_type(NEW.payload,'$.documents')='array'
    THEN json_extract(NEW.payload,'$.documents') ELSE '[]' END) d"""
_SQLITE_POPULATE = '''
INSERT INTO source_document_references(digest,observation_id,source_id,document_url)
 SELECT json_extract(d.value,'$.sha256'),NEW.rowid,r.source_id,json_extract(d.value,'$.url')
 FROM source_runs r JOIN ''' + _SQLITE_DOCUMENTS + '''
 WHERE r.id=NEW.run_id AND d.type='object'
 AND json_type(CASE WHEN d.type='object' THEN d.value ELSE '{}' END,'$.sha256')='text'
 AND json_type(CASE WHEN d.type='object' THEN d.value ELSE '{}' END,'$.url')='text'
 AND length(json_extract(d.value,'$.sha256'))=64
 AND ltrim(json_extract(d.value,'$.sha256'),'0123456789abcdef')=''
 AND length(json_extract(d.value,'$.url'))>0
 ON CONFLICT DO NOTHING;
'''

SQLITE = '''
CREATE TRIGGER IF NOT EXISTS document_reference_insert_guard BEFORE INSERT ON source_document_references
 BEGIN
 SELECT CASE WHEN NOT EXISTS (
  SELECT 1 FROM source_observations o JOIN source_runs r ON r.id=o.run_id,
   json_each(CASE WHEN json_type(o.payload,'$.documents')='array' THEN json_extract(o.payload,'$.documents') ELSE '[]' END) d
  WHERE o.rowid=NEW.observation_id AND r.source_id=NEW.source_id AND d.type='object'
   AND json_type(CASE WHEN d.type='object' THEN d.value ELSE '{}' END,'$.sha256')='text'
   AND json_type(CASE WHEN d.type='object' THEN d.value ELSE '{}' END,'$.url')='text'
   AND json_extract(CASE WHEN d.type='object' THEN d.value ELSE '{}' END,'$.sha256')=NEW.digest
   AND json_extract(CASE WHEN d.type='object' THEN d.value ELSE '{}' END,'$.url')=NEW.document_url
 ) THEN RAISE(ABORT,'Document reference does not match its observation') END;
END;
CREATE TRIGGER IF NOT EXISTS document_reference_immutable BEFORE UPDATE ON source_document_references
 BEGIN SELECT RAISE(ABORT,'Document references are immutable'); END;
CREATE TRIGGER IF NOT EXISTS document_reference_delete BEFORE DELETE ON source_document_references
 BEGIN SELECT RAISE(ABORT,'Document references are immutable'); END;
CREATE TRIGGER IF NOT EXISTS document_reference_observation_delete BEFORE DELETE ON source_observations
 WHEN EXISTS (SELECT 1 FROM source_document_references WHERE observation_id=OLD.rowid)
 BEGIN SELECT RAISE(ABORT,'Observation has retained document references'); END;
CREATE TRIGGER IF NOT EXISTS document_reference_observation_update BEFORE UPDATE ON source_observations
 WHEN EXISTS (
  SELECT 1 FROM source_document_references ref WHERE ref.observation_id=OLD.rowid
   AND (NEW.rowid<>OLD.rowid OR NOT EXISTS (SELECT 1 FROM source_runs r,
    ''' + _SQLITE_DOCUMENTS + ''' WHERE r.id=NEW.run_id AND r.source_id=ref.source_id AND d.type='object'
    AND json_type(CASE WHEN d.type='object' THEN d.value ELSE '{}' END,'$.sha256')='text'
    AND json_type(CASE WHEN d.type='object' THEN d.value ELSE '{}' END,'$.url')='text'
    AND json_extract(CASE WHEN d.type='object' THEN d.value ELSE '{}' END,'$.sha256')=ref.digest
    AND json_extract(CASE WHEN d.type='object' THEN d.value ELSE '{}' END,'$.url')=ref.document_url))
 ) BEGIN SELECT RAISE(ABORT,'Observation document identity is referenced'); END;
CREATE TRIGGER IF NOT EXISTS document_reference_run_update BEFORE UPDATE OF source_id ON source_runs
 WHEN EXISTS (SELECT 1 FROM source_document_references ref JOIN source_observations o
  ON o.rowid=ref.observation_id WHERE o.run_id=OLD.id AND ref.source_id<>NEW.source_id)
 BEGIN SELECT RAISE(ABORT,'Source identity has retained document references'); END;
CREATE TRIGGER IF NOT EXISTS document_reference_populate_insert AFTER INSERT ON source_observations
 BEGIN ''' + _SQLITE_POPULATE + ''' END;
CREATE TRIGGER IF NOT EXISTS document_reference_populate_update AFTER UPDATE OF payload ON source_observations
 BEGIN ''' + _SQLITE_POPULATE + ''' END;
'''

POSTGRES = '''
CREATE OR REPLACE FUNCTION document_reference_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $body$
BEGIN
 IF TG_OP IN ('UPDATE','DELETE') THEN RAISE EXCEPTION 'Document references are immutable'; END IF;
 IF NOT EXISTS (
  SELECT 1 FROM source_observations o JOIN source_runs r ON r.id=o.run_id,
   jsonb_array_elements(CASE WHEN jsonb_typeof(o.payload::jsonb->'documents')='array'
     THEN o.payload::jsonb->'documents' ELSE '[]'::jsonb END) d
  WHERE o.id=NEW.observation_id AND r.source_id=NEW.source_id
   AND jsonb_typeof(d->'sha256')='string' AND jsonb_typeof(d->'url')='string'
   AND d->>'sha256'=NEW.digest AND d->>'url'=NEW.document_url
  -- Keep the checked parent identities stable until this reference commits.
  FOR SHARE OF o,r
 ) THEN RAISE EXCEPTION 'Document reference does not match its observation'; END IF;
 RETURN NEW;
END $body$;
CREATE OR REPLACE FUNCTION document_reference_observation_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $body$
BEGIN
 IF TG_OP='DELETE' THEN
  IF EXISTS (SELECT 1 FROM source_document_references WHERE observation_id=OLD.id) THEN
   RAISE EXCEPTION 'Observation has retained document references'; END IF;
  RETURN OLD;
 END IF;
 IF EXISTS (SELECT 1 FROM source_document_references ref WHERE ref.observation_id=OLD.id
  AND (NEW.id<>OLD.id OR NOT EXISTS (SELECT 1 FROM source_runs r,
   jsonb_array_elements(CASE WHEN jsonb_typeof(NEW.payload::jsonb->'documents')='array'
     THEN NEW.payload::jsonb->'documents' ELSE '[]'::jsonb END) d
   WHERE r.id=NEW.run_id AND r.source_id=ref.source_id
    AND jsonb_typeof(d->'sha256')='string' AND jsonb_typeof(d->'url')='string'
    AND d->>'sha256'=ref.digest AND d->>'url'=ref.document_url))) THEN
  RAISE EXCEPTION 'Observation document identity is referenced';
 END IF;
 RETURN NEW;
END $body$;
CREATE OR REPLACE FUNCTION document_reference_run_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $body$
BEGIN
 IF EXISTS (SELECT 1 FROM source_document_references ref JOIN source_observations o ON o.id=ref.observation_id
  WHERE o.run_id=OLD.id AND ref.source_id<>NEW.source_id) THEN
  RAISE EXCEPTION 'Source identity has retained document references'; END IF;
 RETURN NEW;
END $body$;
CREATE OR REPLACE FUNCTION document_reference_populate() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $body$
BEGIN
 INSERT INTO source_document_references(digest,observation_id,source_id,document_url)
 SELECT d->>'sha256',NEW.id,r.source_id,d->>'url' FROM source_runs r,
  jsonb_array_elements(CASE WHEN jsonb_typeof(NEW.payload::jsonb->'documents')='array'
    THEN NEW.payload::jsonb->'documents' ELSE '[]'::jsonb END) d
 WHERE r.id=NEW.run_id AND jsonb_typeof(d->'sha256')='string' AND jsonb_typeof(d->'url')='string'
  AND length(d->>'sha256')=64 AND ltrim(d->>'sha256','0123456789abcdef')='' AND length(d->>'url')>0
 ON CONFLICT DO NOTHING;
 RETURN NEW;
END $body$;
DO $setup$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='document_reference_observation_fk'
    AND conrelid='source_document_references'::regclass) THEN
  ALTER TABLE source_document_references ADD CONSTRAINT document_reference_observation_fk
   FOREIGN KEY(observation_id) REFERENCES source_observations(id);
 END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='document_reference_insert_guard'
    AND tgrelid='source_document_references'::regclass) THEN
  CREATE TRIGGER document_reference_insert_guard BEFORE INSERT OR UPDATE OR DELETE ON source_document_references
   FOR EACH ROW EXECUTE FUNCTION document_reference_guard();
  CREATE TRIGGER document_reference_observation_guard BEFORE UPDATE OR DELETE ON source_observations
   FOR EACH ROW EXECUTE FUNCTION document_reference_observation_guard();
  CREATE TRIGGER document_reference_run_guard BEFORE UPDATE OF source_id ON source_runs
   FOR EACH ROW EXECUTE FUNCTION document_reference_run_guard();
  CREATE TRIGGER document_reference_populate AFTER INSERT OR UPDATE OF payload ON source_observations
   FOR EACH ROW EXECUTE FUNCTION document_reference_populate();
 END IF;
 IF to_regrole('dentro_application') IS NOT NULL THEN
  GRANT SELECT,INSERT ON source_document_references TO dentro_application;
 END IF;
END $setup$;
'''
