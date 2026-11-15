-- Run only on the selected current-schema candidate as its maintenance owner.
DO $roles$ DECLARE role_name TEXT; BEGIN
 FOREACH role_name IN ARRAY ARRAY['dentro_storage_runtime','dentro_storage_migrator','dentro_storage_executor'] LOOP
  IF to_regrole(role_name) IS NULL THEN
   EXECUTE format('CREATE ROLE %I NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS',role_name);
  END IF;
  IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname=role_name AND
   (rolsuper OR rolcanlogin OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
   OR EXISTS(SELECT 1 FROM pg_auth_members WHERE member=to_regrole(role_name)) THEN
   RAISE EXCEPTION 'Storage capability role has unexpected login, privilege or inherited membership: %',role_name;
  END IF;
  EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I',current_schema(),role_name);
 END LOOP;
END $roles$;
DO $executor$ BEGIN
 IF EXISTS(SELECT 1 FROM pg_auth_members WHERE roleid=to_regrole('dentro_storage_executor')) THEN
  RAISE EXCEPTION 'Storage executor must not have role members'; END IF;
END $executor$;
GRANT SELECT ON source_runs,source_observations,application_schema_state,observation_storage_policies,
 observation_text_blobs,observation_snapshots,observation_snapshot_strings,observation_storage_pins,
 observation_storage_control,observation_listing_keys TO dentro_storage_runtime,dentro_storage_migrator;
GRANT EXECUTE ON FUNCTION observation_storage_write(BIGINT,JSONB,JSONB,TEXT) TO dentro_storage_runtime,dentro_storage_migrator;
GRANT EXECUTE ON FUNCTION observation_storage_fence(JSONB) TO dentro_storage_runtime,dentro_storage_migrator;
GRANT INSERT ON observation_listing_keys TO dentro_storage_runtime,dentro_storage_migrator;
GRANT SELECT ON observation_storage_migrations,observation_storage_migration_items,observation_storage_conversions,
 observation_storage_conversion_items,observation_storage_conversion_turns,observation_storage_reversals,
 observation_storage_reverse_items,observation_storage_reverse_turns TO dentro_storage_migrator;
GRANT INSERT,UPDATE ON observation_storage_migrations,observation_storage_conversions,observation_storage_reversals TO dentro_storage_migrator;
GRANT INSERT ON observation_storage_migration_items,observation_storage_conversion_items,observation_storage_conversion_turns,
 observation_storage_reverse_items,observation_storage_reverse_turns TO dentro_storage_migrator;
GRANT EXECUTE ON FUNCTION pg_catalog.pg_control_system() TO dentro_storage_migrator;
-- Only the verified function owns content/observation mutation. Membership in
-- the existing application role must not reintroduce arbitrary binding writes.
REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON source_observations FROM dentro_application,dentro_storage_runtime,dentro_storage_migrator;
REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON observation_storage_policies,observation_text_blobs,
 observation_snapshots,observation_snapshot_strings,observation_storage_pins,observation_storage_control
 FROM dentro_storage_runtime,dentro_storage_migrator;
GRANT INSERT ON observation_storage_pins TO dentro_storage_migrator;
DO $legacy_inline$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_namespace WHERE nspname=current_schema()
    AND nspowner=to_regrole('dentro_candidate_owner_v1')) THEN
  GRANT INSERT(run_id,payload),UPDATE(payload) ON source_observations TO dentro_application;
 END IF;
END $legacy_inline$;
-- The definer has no login, memberships, schema ownership, validation authority
-- or content UPDATE/DELETE rights. Callers receive EXECUTE, never this role.
GRANT SELECT ON source_runs,source_observations,observation_storage_policies,observation_storage_control,
 observation_snapshots,observation_snapshot_strings,observation_text_blobs,observation_storage_pins
 TO dentro_storage_executor;
GRANT INSERT ON observation_snapshots,observation_snapshot_strings,observation_text_blobs,source_observations
 TO dentro_storage_executor;
GRANT SELECT,INSERT ON source_document_references TO dentro_storage_executor;
GRANT UPDATE(payload,payload_storage_version,payload_storage_policy_id,original_payload_sha256,
 payload_projection_sha256,payload_snapshot_id) ON source_observations TO dentro_storage_executor;
GRANT UPDATE(id) ON source_runs TO dentro_storage_executor;
GRANT UPDATE(created_at) ON observation_storage_pins TO dentro_storage_executor;
DO $sequence$ DECLARE sequence_name TEXT; BEGIN
 sequence_name:=pg_get_serial_sequence('source_observations','id');
 EXECUTE format('GRANT USAGE,SELECT ON SEQUENCE %s TO dentro_storage_executor',sequence_name);
END $sequence$;
GRANT EXECUTE ON FUNCTION observation_packet_verify(JSONB),observation_packet_intern(JSONB) TO dentro_storage_executor;
DO $owner$ BEGIN
 EXECUTE format('GRANT CREATE ON SCHEMA %I TO dentro_storage_executor',current_schema());
 ALTER FUNCTION observation_storage_write(BIGINT,JSONB,JSONB,TEXT) OWNER TO dentro_storage_executor;
 ALTER FUNCTION observation_storage_fence(JSONB) OWNER TO dentro_storage_executor;
 EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM dentro_storage_executor',current_schema());
END $owner$;
