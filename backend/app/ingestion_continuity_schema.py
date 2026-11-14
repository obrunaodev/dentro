"""Owner-authenticated obligations with separately writable activation outcomes."""
SCHEMA='''
CREATE TABLE IF NOT EXISTS ingestion_destination_continuity (
 id TEXT PRIMARY KEY, selection_id TEXT NOT NULL REFERENCES ingestion_retirement_selections(id),
 source_id TEXT NOT NULL, association_id TEXT NOT NULL, payload TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('staged','bound','blocked')),
 result TEXT NOT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS ingestion_continuity_pending ON ingestion_destination_continuity(source_id,state,updated_at,id);
CREATE INDEX IF NOT EXISTS ingestion_continuity_association ON ingestion_destination_continuity(association_id,state);
INSERT INTO ingestion_schema_versions VALUES (59,'paused destination continuity obligations') ON CONFLICT DO NOTHING;
'''

POSTGRES='''
DO $continuity$ DECLARE role_name TEXT; BEGIN
 REVOKE ALL ON ingestion_destination_continuity FROM PUBLIC;
 FOREACH role_name IN ARRAY ARRAY['dentro_application','dentro_page_validator'] LOOP
  IF to_regrole(role_name) IS NOT NULL THEN
   EXECUTE format('REVOKE ALL ON ingestion_destination_continuity FROM %I',role_name);
   EXECUTE format('GRANT SELECT ON ingestion_destination_continuity TO %I',role_name);
  END IF;
 END LOOP;
 IF to_regrole('dentro_application') IS NOT NULL THEN
  GRANT UPDATE(state,result,updated_at) ON ingestion_destination_continuity TO dentro_application;
 END IF;
END $continuity$;
'''
