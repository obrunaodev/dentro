"""Install a narrow, independently verified storage write boundary without granting table mutation."""
import hashlib
import json

from .observation_content import storage_policy

_POLICY_ID, _POLICY = storage_policy()
_DESCRIPTOR = json.dumps(_POLICY, sort_keys=True, ensure_ascii=True, separators=(',', ':'))
_CONTROL = int.from_bytes(hashlib.sha256(b'dentro:observation-storage-lock:v1\0control\0singleton').digest()[:8], 'big', signed=True)

SCHEMA = r'''
CREATE OR REPLACE FUNCTION observation_packet_verify(p JSONB) RETURNS VOID
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE raw TEXT:=p->>'raw'; template TEXT:=p->>'template'; data BYTEA; restored BYTEA;
 marked BYTEA; marked_json JSONB; slots JSONB:=p->'slots'; blobs JSONB:=p->'blobs'; item RECORD;
 count_slots INTEGER; canonical_slots TEXT; descriptor TEXT; nodes BIGINT; depth INTEGER;
BEGIN
 IF octet_length(p::text)>167772160 OR raw IS NULL OR template IS NULL
  OR jsonb_typeof(p->'raw') IS DISTINCT FROM 'string' OR jsonb_typeof(p->'template') IS DISTINCT FROM 'string'
  OR octet_length(raw) NOT BETWEEN 1 AND 33554432 OR octet_length(template)>33554432
  OR NOT (raw IS JSON OBJECT WITH UNIQUE KEYS) OR NOT (template IS JSON OBJECT WITH UNIQUE KEYS)
  OR p->>'policy_id' IS DISTINCT FROM '__POLICY_ID__'
  OR jsonb_typeof(slots) IS DISTINCT FROM 'array' OR jsonb_typeof(blobs) IS DISTINCT FROM 'object' THEN
  RAISE EXCEPTION 'storage_integrity_error: invalid or oversized storage packet'; END IF;
 -- JSON (rather than JSONB) retains each original string token's escape spelling.
 -- This checks the codec's byte threshold without introducing another lexer.
 IF EXISTS(SELECT 1 FROM (
  SELECT (template::json)->'act_text' AS value UNION ALL
  SELECT doc->'text' FROM json_array_elements(CASE WHEN json_typeof((template::json)->'documents')='array'
    THEN (template::json)->'documents' ELSE '[]'::json END) doc UNION ALL
  SELECT page->'text' FROM json_array_elements(CASE WHEN json_typeof((template::json)->'documents')='array'
    THEN (template::json)->'documents' ELSE '[]'::json END) doc
    CROSS JOIN LATERAL json_array_elements(CASE WHEN json_typeof(doc->'pages')='array' THEN doc->'pages' ELSE '[]'::json END) page
 ) eligible WHERE json_typeof(value)='string' AND octet_length(value::text)>=4096) THEN
  RAISE EXCEPTION 'storage_integrity_error: eligible template string was not externalized'; END IF;
 WITH RECURSIVE tree(value,level) AS (
  SELECT raw::jsonb,0 UNION ALL
  SELECT child.value,t.level+1 FROM tree t CROSS JOIN LATERAL (
   SELECT value FROM jsonb_each(CASE WHEN jsonb_typeof(t.value)='object' THEN t.value ELSE '{}'::jsonb END)
   UNION ALL SELECT value FROM jsonb_array_elements(CASE WHEN jsonb_typeof(t.value)='array' THEN t.value ELSE '[]'::jsonb END)
  ) child WHERE t.level<=64
 ) SELECT count(*),max(level) INTO nodes,depth FROM (SELECT * FROM tree LIMIT 1000001) bounded;
 IF nodes>1000000 OR depth>64 THEN RAISE EXCEPTION 'storage_budget_exceeded: JSON structure'; END IF;
 count_slots:=jsonb_array_length(slots); data:=convert_to(template,'UTF8');
 IF count_slots=0 THEN
  IF raw<>template OR p->>'snapshot_id' IS NOT NULL OR blobs<>'{}'::jsonb THEN
   RAISE EXCEPTION 'storage_integrity_error: invalid inline packet'; END IF;
  RETURN;
 END IF;
 IF count_slots>8192 OR octet_length(slots::text)>18874368 THEN
  RAISE EXCEPTION 'storage_budget_exceeded: manifest'; END IF;
 IF (SELECT coalesce(sum(octet_length(value #>> '{}')),0) FROM jsonb_each(blobs))>33554432 THEN
  RAISE EXCEPTION 'storage_budget_exceeded: blob bodies'; END IF;
 IF EXISTS(SELECT 1 FROM observation_storage_policies policy WHERE policy.policy_id='__POLICY_ID__' AND policy.descriptor<>'__POLICY_DESCRIPTOR__') THEN
  RAISE EXCEPTION 'storage_unsupported_format: policy unavailable'; END IF;
 IF EXISTS(SELECT 1 FROM jsonb_to_recordset(slots) s(ordinal INTEGER,byte_offset INTEGER,json_pointer TEXT,blob_sha256 TEXT)
  WHERE ordinal IS NULL OR byte_offset IS NULL OR json_pointer IS NULL OR blob_sha256 IS NULL) THEN
  RAISE EXCEPTION 'storage_integrity_error: incomplete slot'; END IF;
 IF (SELECT count(DISTINCT value->>'json_pointer') FROM jsonb_array_elements(slots))<>count_slots
  OR (SELECT count(*) FROM jsonb_each(blobs))<>(SELECT count(DISTINCT value->>'blob_sha256') FROM jsonb_array_elements(slots)) THEN
  RAISE EXCEPTION 'storage_integrity_error: duplicate pointer or unused blob'; END IF;
 FOR item IN SELECT s.*,row_number() OVER(ORDER BY ordinal)-1 AS expected,
   lag(byte_offset+4,1,0) OVER(ORDER BY ordinal) AS previous
   FROM jsonb_to_recordset(slots) s(ordinal INTEGER,byte_offset INTEGER,json_pointer TEXT,blob_sha256 TEXT)
 LOOP
  IF item.ordinal<>item.expected OR item.byte_offset<item.previous OR item.byte_offset>octet_length(template)-4
   OR item.blob_sha256 !~ '^[a-f0-9]{64}$' OR NOT blobs ? item.blob_sha256
   OR substring(data FROM item.byte_offset+1 FOR 4)<>convert_to('null','UTF8')
   OR item.json_pointer !~ '^/act_text$|^/documents/(0|[1-9][0-9]*)/text$|^/documents/(0|[1-9][0-9]*)/pages/(0|[1-9][0-9]*)/text$'
   OR (template::jsonb #> string_to_array(substring(item.json_pointer FROM 2),'/')) IS DISTINCT FROM 'null'::jsonb
   OR (item.json_pointer LIKE '/documents/%' AND jsonb_typeof(template::jsonb->'documents') IS DISTINCT FROM 'array')
   OR (item.json_pointer LIKE '/documents/%/pages/%' AND jsonb_typeof(template::jsonb #> ARRAY['documents',split_part(item.json_pointer,'/',3),'pages']) IS DISTINCT FROM 'array') THEN
   RAISE EXCEPTION 'storage_integrity_error: invalid slot position'; END IF;
 END LOOP;
 FOR item IN SELECT key,value #>> '{}' AS literal,jsonb_typeof(value) AS kind FROM jsonb_each(blobs) LOOP
  IF item.kind IS DISTINCT FROM 'string' OR jsonb_typeof(item.literal::jsonb) IS DISTINCT FROM 'string'
   OR left(item.literal,1)<>'"' OR right(item.literal,1)<>'"'
   OR octet_length(item.literal) NOT BETWEEN 4096 AND 33554432
   OR item.key<>encode(sha256(decode('64656e74726f3a6f62736572766174696f6e2d6a736f6e2d737472696e673a763100','hex')||convert_to(item.literal,'UTF8')),'hex') THEN
   RAISE EXCEPTION 'storage_integrity_error: invalid string blob'; END IF;
 END LOOP;
 WITH ordered AS (SELECT s.*,lag(byte_offset+4,1,0) OVER(ORDER BY ordinal) AS previous
  FROM jsonb_to_recordset(slots) s(ordinal INTEGER,byte_offset INTEGER,json_pointer TEXT,blob_sha256 TEXT))
 SELECT string_agg(substring(data FROM previous+1 FOR byte_offset-previous)||convert_to(blobs->>blob_sha256,'UTF8'),''::bytea ORDER BY ordinal)
    ||substring(data FROM max(byte_offset)+5),
  string_agg(substring(data FROM previous+1 FOR byte_offset-previous)||convert_to(to_json('dentro-slot-'||ordinal)::text,'UTF8'),''::bytea ORDER BY ordinal)
    ||substring(data FROM max(byte_offset)+5),
  '['||string_agg(format('{"blob_sha256":"%s","byte_offset":%s,"json_pointer":"%s","ordinal":%s}',blob_sha256,byte_offset,json_pointer,ordinal),',' ORDER BY ordinal)||']'
 INTO restored,marked,canonical_slots FROM ordered;
 IF restored IS DISTINCT FROM convert_to(raw,'UTF8') THEN RAISE EXCEPTION 'storage_integrity_error: original bytes differ'; END IF;
 marked_json:=convert_from(marked,'UTF8')::jsonb;
 IF EXISTS(SELECT 1 FROM jsonb_to_recordset(slots) s(ordinal INTEGER,json_pointer TEXT)
  WHERE marked_json #> string_to_array(substring(json_pointer FROM 2),'/') IS DISTINCT FROM to_jsonb('dentro-slot-'||ordinal)) THEN
  RAISE EXCEPTION 'storage_integrity_error: pointer does not identify its byte offset'; END IF;
 descriptor:=format('{"codec_version":1,"format_version":2,"original_bytes":%s,"original_sha256":"%s","policy_id":"%s","slots":%s,"template_bytes":%s,"template_sha256":"%s"}',
  octet_length(raw),encode(sha256(convert_to(raw,'UTF8')),'hex'),'__POLICY_ID__',canonical_slots,octet_length(template),encode(sha256(data),'hex'));
 IF p->>'snapshot_id' IS DISTINCT FROM encode(sha256(decode('64656e74726f3a6f62736572766174696f6e2d736e617073686f743a763100','hex')||convert_to(descriptor,'UTF8')),'hex') THEN
  RAISE EXCEPTION 'storage_integrity_error: snapshot identity'; END IF;
END $$;

CREATE OR REPLACE FUNCTION observation_packet_intern(p JSONB) RETURNS VOID
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE item RECORD; root observation_snapshots%ROWTYPE; existing BOOLEAN;
BEGIN
 SELECT * INTO root FROM observation_snapshots WHERE snapshot_id=p->>'snapshot_id'; existing:=FOUND;
 FOR item IN SELECT key,value #>> '{}' AS literal FROM jsonb_each(p->'blobs') ORDER BY key LOOP
  IF NOT pg_try_advisory_xact_lock(('x'||left(encode(sha256(decode('64656e74726f3a6f62736572766174696f6e2d73746f726167652d6c6f636b3a763100','hex')||convert_to('blob','UTF8')||decode('00','hex')||convert_to(item.key,'UTF8')),'hex'),16))::bit(64)::bigint) THEN
   RAISE EXCEPTION 'storage_contention: blob busy'; END IF;
  IF NOT existing THEN
   IF EXISTS(SELECT 1 FROM observation_snapshot_strings s LEFT JOIN observation_text_blobs b USING(blob_sha256) WHERE s.blob_sha256=item.key AND b.blob_sha256 IS NULL) THEN
    RAISE EXCEPTION 'storage_unavailable: retained blob missing'; END IF;
   INSERT INTO observation_text_blobs(blob_sha256,kind,literal,literal_bytes) VALUES(item.key,'json-string-v1',item.literal,octet_length(item.literal)) ON CONFLICT DO NOTHING;
  END IF;
  IF NOT EXISTS(SELECT 1 FROM observation_text_blobs WHERE blob_sha256=item.key AND kind='json-string-v1'
    AND convert_to(literal,'UTF8')=convert_to(item.literal,'UTF8') AND literal_bytes=octet_length(item.literal)) THEN
   RAISE EXCEPTION 'storage_integrity_error: retained blob differs'; END IF;
 END LOOP;
 IF existing THEN
  IF root.policy_id<>'__POLICY_ID__' OR root.codec_version<>1 OR root.format_version<>2
   OR root.original_sha256<>encode(sha256(convert_to(p->>'raw','UTF8')),'hex') OR root.original_bytes<>octet_length(p->>'raw')
   OR convert_to(root.template,'UTF8')<>convert_to(p->>'template','UTF8') OR root.template_sha256<>encode(sha256(convert_to(p->>'template','UTF8')),'hex')
   OR root.template_bytes<>octet_length(p->>'template') OR root.slot_count<>jsonb_array_length(p->'slots')
   OR (SELECT jsonb_agg(jsonb_build_object('ordinal',ordinal,'byte_offset',byte_offset,'json_pointer',json_pointer,'blob_sha256',blob_sha256) ORDER BY ordinal)
       FROM observation_snapshot_strings WHERE snapshot_id=root.snapshot_id) IS DISTINCT FROM p->'slots' THEN
   RAISE EXCEPTION 'storage_integrity_error: retained snapshot differs'; END IF;
 ELSE
  IF EXISTS(SELECT 1 FROM source_observations WHERE payload_snapshot_id=p->>'snapshot_id') THEN
   RAISE EXCEPTION 'storage_unavailable: retained snapshot missing'; END IF;
  INSERT INTO observation_snapshots(snapshot_id,format_version,codec_version,policy_id,original_sha256,original_bytes,template,template_sha256,template_bytes,slot_count)
   VALUES(p->>'snapshot_id',2,1,'__POLICY_ID__',encode(sha256(convert_to(p->>'raw','UTF8')),'hex'),octet_length(p->>'raw'),p->>'template',encode(sha256(convert_to(p->>'template','UTF8')),'hex'),octet_length(p->>'template'),jsonb_array_length(p->'slots'));
  INSERT INTO observation_snapshot_strings SELECT p->>'snapshot_id',ordinal,byte_offset,json_pointer,blob_sha256
   FROM jsonb_to_recordset(p->'slots') s(ordinal INTEGER,byte_offset INTEGER,json_pointer TEXT,blob_sha256 TEXT);
 END IF;
END $$;

CREATE OR REPLACE FUNCTION observation_storage_write(p_run BIGINT,p JSONB,expected JSONB DEFAULT NULL,reverse_owner TEXT DEFAULT NULL)
RETURNS TABLE(observation_id BIGINT,storage_version INTEGER,storage_generation BIGINT)
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE control observation_storage_control%ROWTYPE; old source_observations%ROWTYPE; parent source_runs%ROWTYPE;
 referenced BOOLEAN; digest TEXT; template_hash TEXT; old_size BIGINT; old_hash TEXT;
BEGIN
 PERFORM observation_packet_verify(p);
 IF expected IS NOT NULL AND (jsonb_typeof(expected) IS DISTINCT FROM 'object' OR NOT expected ?&
  ARRAY['observation_id','run_id','source_id','checked_at','source_status','binding','original_sha256','original_bytes']) THEN
  RAISE EXCEPTION 'storage_integrity_error: incomplete expected binding'; END IF;
 IF expected IS NOT NULL AND NOT pg_has_role(session_user,'dentro_storage_migrator','MEMBER') THEN
  RAISE EXCEPTION 'storage_permission_denied: rebind requires migration authority'; END IF;
 IF expected IS NULL AND NOT pg_has_role(session_user,'dentro_storage_runtime','MEMBER') THEN
  RAISE EXCEPTION 'storage_permission_denied: append requires runtime authority'; END IF;
 IF reverse_owner IS NOT NULL AND expected IS NULL THEN RAISE EXCEPTION 'storage_integrity_error: reverse without expected binding'; END IF;
 IF NOT pg_try_advisory_xact_lock_shared(__CONTROL_LOCK__) THEN RAISE EXCEPTION 'storage_contention: control busy'; END IF;
 SELECT * INTO control FROM observation_storage_control WHERE id=1;
 IF NOT FOUND OR control.required_capability<>'observation-storage-v1' OR control.mode NOT IN ('inline_only','mixed','normalized_required','rollback_compatible') THEN
  RAISE EXCEPTION 'storage_unsupported_format: storage control'; END IF;
 digest:=encode(sha256(convert_to(p->>'raw','UTF8')),'hex'); template_hash:=encode(sha256(convert_to(p->>'template','UTF8')),'hex');
 referenced:=jsonb_array_length(p->'slots')>0 AND control.mode IN ('mixed','normalized_required');
 IF referenced AND (control.write_policy_id IS DISTINCT FROM '__POLICY_ID__' OR NOT EXISTS(
  SELECT 1 FROM observation_storage_policies WHERE policy_id='__POLICY_ID__' AND descriptor='__POLICY_DESCRIPTOR__')) THEN
  RAISE EXCEPTION 'storage_unsupported_format: write policy changed'; END IF;
 IF expected IS NOT NULL THEN
  SELECT * INTO old FROM source_observations WHERE id=(expected->>'observation_id')::bigint FOR UPDATE NOWAIT;
  IF NOT FOUND OR old.run_id<>p_run OR old.run_id<>(expected->>'run_id')::bigint
   OR jsonb_build_array(old.payload_storage_version,old.payload_storage_generation,old.payload_storage_policy_id,old.original_payload_sha256,old.payload_projection_sha256,old.payload_snapshot_id) IS DISTINCT FROM expected->'binding' THEN
   RAISE EXCEPTION 'storage_changed: observation binding'; END IF;
  IF old.payload_storage_version=1 THEN old_size:=octet_length(old.payload);old_hash:=encode(sha256(convert_to(old.payload,'UTF8')),'hex');
  ELSE SELECT original_bytes,original_sha256 INTO old_size,old_hash FROM observation_snapshots WHERE snapshot_id=old.payload_snapshot_id; END IF;
  IF old_hash IS DISTINCT FROM digest OR old_size IS DISTINCT FROM octet_length(p->>'raw')
   OR expected->>'original_sha256' IS DISTINCT FROM digest OR (expected->>'original_bytes')::bigint IS DISTINCT FROM old_size THEN
   RAISE EXCEPTION 'storage_changed: rebind must preserve original bytes'; END IF;
 END IF;
 SELECT * INTO parent FROM source_runs WHERE id=p_run FOR SHARE NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION 'storage_changed: parent missing'; END IF;
 IF expected IS NOT NULL AND (parent.source_id IS DISTINCT FROM expected->>'source_id'
   OR parent.checked_at IS DISTINCT FROM expected->>'checked_at' OR parent.status IS DISTINCT FROM expected->>'source_status') THEN
  RAISE EXCEPTION 'storage_changed: parent identity'; END IF;
 IF reverse_owner IS NOT NULL THEN
  IF control.mode<>'rollback_compatible' OR old.payload_storage_version<>2 OR old.payload_snapshot_id IS DISTINCT FROM p->>'snapshot_id'
   OR NOT EXISTS(SELECT 1 FROM observation_storage_pins WHERE snapshot_id=old.payload_snapshot_id AND owner_kind='migration' AND owner_id=reverse_owner FOR SHARE NOWAIT) THEN
   RAISE EXCEPTION 'storage_unavailable: reverse requires its exact pinned binding'; END IF;
  referenced:=false;
 ELSIF old.payload_storage_version=2 AND NOT referenced THEN RAISE EXCEPTION 'storage_unsupported_format: use reverse interface'; END IF;
 IF referenced OR reverse_owner IS NOT NULL THEN
  IF NOT pg_try_advisory_xact_lock(('x'||left(encode(sha256(decode('64656e74726f3a6f62736572766174696f6e2d73746f726167652d6c6f636b3a763100','hex')||convert_to('snapshot','UTF8')||decode('00','hex')||convert_to(p->>'snapshot_id','UTF8')),'hex'),16))::bit(64)::bigint) THEN
   RAISE EXCEPTION 'storage_contention: snapshot busy'; END IF;
  PERFORM observation_packet_intern(p);
 END IF;
 IF expected IS NULL THEN
  RETURN QUERY INSERT INTO source_observations(run_id,payload,payload_storage_version,payload_storage_policy_id,original_payload_sha256,payload_projection_sha256,payload_snapshot_id)
   VALUES(p_run,CASE WHEN referenced THEN p->>'template' ELSE p->>'raw' END,CASE WHEN referenced THEN 2 ELSE 1 END,
    CASE WHEN referenced THEN '__POLICY_ID__' END,CASE WHEN referenced THEN digest END,CASE WHEN referenced THEN template_hash END,CASE WHEN referenced THEN p->>'snapshot_id' END)
   RETURNING id,payload_storage_version,payload_storage_generation;
 ELSIF old.payload_storage_version=1 AND NOT referenced OR referenced AND old.payload_snapshot_id=p->>'snapshot_id' THEN
  RETURN QUERY SELECT old.id,old.payload_storage_version,old.payload_storage_generation;
 ELSE
  RETURN QUERY UPDATE source_observations SET payload=CASE WHEN referenced THEN p->>'template' ELSE p->>'raw' END,
   payload_storage_version=CASE WHEN referenced THEN 2 ELSE 1 END,payload_storage_policy_id=CASE WHEN referenced THEN '__POLICY_ID__' END,
   original_payload_sha256=CASE WHEN referenced THEN digest END,payload_projection_sha256=CASE WHEN referenced THEN template_hash END,
   payload_snapshot_id=CASE WHEN referenced THEN p->>'snapshot_id' END WHERE id=old.id RETURNING id,payload_storage_version,payload_storage_generation;
 END IF;
END $$;
CREATE OR REPLACE FUNCTION observation_storage_fence(e JSONB) RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE observed source_observations%ROWTYPE; parent source_runs%ROWTYPE; digest TEXT; size BIGINT;
BEGIN
 IF e IS NULL OR jsonb_typeof(e) IS DISTINCT FROM 'object' THEN RAISE EXCEPTION 'storage_changed: missing read token'; END IF;
 IF NOT pg_try_advisory_xact_lock_shared(__CONTROL_LOCK__) THEN RAISE EXCEPTION 'storage_contention: control busy'; END IF;
 IF NOT EXISTS(SELECT 1 FROM observation_storage_control WHERE id=1 AND required_capability='observation-storage-v1'
  AND mode IN ('inline_only','mixed','normalized_required','rollback_compatible')) THEN RAISE EXCEPTION 'storage_unsupported_format: control'; END IF;
 SELECT * INTO observed FROM source_observations WHERE id=(e->>'observation_id')::bigint FOR SHARE NOWAIT;
 IF NOT FOUND OR observed.run_id IS DISTINCT FROM (e->>'run_id')::bigint OR
  jsonb_build_array(observed.payload_storage_version,observed.payload_storage_generation,observed.payload_storage_policy_id,
   observed.original_payload_sha256,observed.payload_projection_sha256,observed.payload_snapshot_id) IS DISTINCT FROM e->'binding' THEN
  RAISE EXCEPTION 'storage_changed: observation binding'; END IF;
 SELECT * INTO parent FROM source_runs WHERE id=observed.run_id FOR SHARE NOWAIT;
 IF NOT FOUND OR parent.source_id IS DISTINCT FROM e->>'source_id' OR parent.checked_at IS DISTINCT FROM e->>'checked_at'
  OR parent.status IS DISTINCT FROM e->>'source_status' THEN RAISE EXCEPTION 'storage_changed: parent identity'; END IF;
 IF observed.payload_storage_version=1 THEN
  digest:=encode(sha256(convert_to(observed.payload,'UTF8')),'hex');size:=octet_length(observed.payload);
 ELSE SELECT original_sha256,original_bytes INTO digest,size FROM observation_snapshots WHERE snapshot_id=observed.payload_snapshot_id; END IF;
 IF digest IS NULL OR digest IS DISTINCT FROM e->>'original_sha256' OR size IS DISTINCT FROM (e->>'original_bytes')::bigint THEN
  RAISE EXCEPTION 'storage_changed: original read identity'; END IF;
END $$;
REVOKE ALL ON FUNCTION observation_packet_verify(JSONB),observation_packet_intern(JSONB),observation_storage_write(BIGINT,JSONB,JSONB,TEXT),observation_storage_fence(JSONB) FROM PUBLIC;
INSERT INTO ingestion_schema_versions VALUES (67,'restricted verified observation storage interface') ON CONFLICT DO NOTHING;
'''.replace('__POLICY_ID__', _POLICY_ID).replace('__POLICY_DESCRIPTOR__', _DESCRIPTOR.replace("'", "''")).replace('__CONTROL_LOCK__', str(_CONTROL))
