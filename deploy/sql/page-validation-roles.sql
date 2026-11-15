-- Execute as the migration owner in the application schema.
DO $$
DECLARE target_schema TEXT := current_schema();
BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='dentro_page_validator') THEN
  CREATE ROLE dentro_page_validator NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
 END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='dentro_application') THEN
  CREATE ROLE dentro_application NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
 END IF;
 EXECUTE format('GRANT USAGE ON SCHEMA %I TO dentro_page_validator,dentro_application',target_schema);
 EXECUTE format('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA %I TO dentro_application',target_schema);
 EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO dentro_page_validator,dentro_application',target_schema);
 EXECUTE format('GRANT INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA %I TO dentro_application',target_schema);
END $$;
REVOKE ALL ON page_validation_decisions,page_validation_selections,page_validation_evidence,page_validation_outbox FROM PUBLIC;
REVOKE INSERT,UPDATE,DELETE,TRUNCATE ON page_validation_decisions,page_validation_selections,
 page_validation_evidence,page_validation_outbox FROM dentro_application;
REVOKE UPDATE,DELETE,TRUNCATE ON page_validation_candidates,page_validation_policies FROM dentro_application;
GRANT SELECT,INSERT ON page_validation_decisions,page_validation_evidence,page_validation_outbox TO dentro_page_validator;
GRANT SELECT,INSERT,UPDATE ON page_validation_selections TO dentro_page_validator;
GRANT INSERT,UPDATE ON worker_jobs,ingestion_subjects,processing_turns,ingestion_turn_inputs TO dentro_page_validator;
GRANT UPDATE ON ingestion_dispatch_state,page_validation_requests,page_validation_targets,page_validation_requirements TO dentro_page_validator;
GRANT UPDATE(updated_at) ON discovery_records TO dentro_page_validator;

GRANT INSERT ON ingestion_pdf_metadata TO dentro_page_validator;

GRANT UPDATE ON catalog_state,ingestion_hierarchy_publication_state TO dentro_page_validator;

GRANT INSERT ON page_validation_deliveries TO dentro_page_validator;

-- Legacy evidence remains audit history and cannot authorize current selections.
REVOKE UPDATE,DELETE,TRUNCATE ON page_validation_legacy_pages,page_validation_job_migrations FROM dentro_application;

REVOKE UPDATE,DELETE,TRUNCATE ON page_validation_model_history FROM dentro_application;

-- Enrollment must not be removed to reactivate mutable legacy acceptance flags.
REVOKE DELETE,TRUNCATE ON page_validation_requirements FROM PUBLIC,dentro_application,dentro_page_validator;
GRANT INSERT ON page_validation_enrollments TO dentro_application,dentro_page_validator;
REVOKE UPDATE,DELETE,TRUNCATE ON page_validation_enrollments FROM PUBLIC,dentro_application,dentro_page_validator;

-- Manifest provenance and selection evidence are owner-maintenance writes, never application claims.
DO $selection$ BEGIN
 IF to_regclass('ingestion_registered_manifests') IS NOT NULL THEN
  REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON ingestion_registered_manifests,ingestion_retirement_selections
   FROM PUBLIC,dentro_application,dentro_page_validator;
 END IF;
END $selection$;

DO $continuity$ BEGIN
 IF to_regclass('ingestion_destination_continuity') IS NOT NULL THEN
  REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON ingestion_destination_continuity
   FROM PUBLIC,dentro_application,dentro_page_validator;
  GRANT UPDATE(state,result,updated_at) ON ingestion_destination_continuity TO dentro_application;
 END IF;
END $continuity$;

DO $retirement$ BEGIN
 IF to_regclass('ingestion_retirement_bindings') IS NOT NULL THEN
  REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON
   ingestion_retirement_bindings,ingestion_retirement_members,ingestion_retired_jobs,ingestion_retirement_plans
   FROM PUBLIC,dentro_application,dentro_page_validator;
 END IF;
END $retirement$;

-- The broad application grants above must not undo storage-owner boundaries.
-- A capable write interface and migration login are qualified separately;
-- being a validator never grants storage-control or content-mutation authority.
DO $storage$ DECLARE storage_table TEXT; BEGIN
 FOREACH storage_table IN ARRAY ARRAY[
  'observation_storage_policies','observation_text_blobs','observation_snapshots',
  'observation_snapshot_strings','observation_storage_pins','observation_storage_control',
  'observation_listing_keys','observation_write_receipts','observation_storage_migrations',
  'observation_storage_migration_items','observation_storage_conversions',
  'observation_storage_conversion_items','observation_storage_conversion_turns',
  'observation_storage_reversals','observation_storage_reverse_items','observation_storage_reverse_turns'] LOOP
  IF to_regclass(storage_table) IS NOT NULL THEN
   EXECUTE format('REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON %I FROM PUBLIC,dentro_application,dentro_page_validator',storage_table);
   EXECUTE format('GRANT SELECT ON %I TO dentro_application,dentro_page_validator',storage_table);
  END IF;
 END LOOP;
END $storage$;
-- Canonical inline writes retain their generation key and immutable operation
-- receipt; these append-only records grant neither content-pool nor control writes.
GRANT INSERT ON observation_listing_keys,observation_write_receipts TO dentro_application;
DO $restricted_store$ BEGIN
 IF EXISTS(SELECT FROM pg_namespace WHERE nspname=current_schema()
           AND nspowner=to_regrole('dentro_candidate_owner_v1')) THEN
  -- A missing RPC grant must fail closed for versioned candidate consumers.
  REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON source_observations FROM dentro_application;
  REVOKE INSERT,UPDATE,DELETE,TRUNCATE ON application_schema_state FROM dentro_application;
 ELSIF to_regrole('dentro_storage_runtime') IS NOT NULL AND
       to_regprocedure('observation_storage_write(bigint,jsonb,jsonb,text)') IS NOT NULL THEN
  IF has_function_privilege('dentro_storage_runtime','observation_storage_write(bigint,jsonb,jsonb,text)','EXECUTE') THEN
   REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON source_observations FROM dentro_application;
   GRANT INSERT(run_id,payload),UPDATE(payload) ON source_observations TO dentro_application;
  END IF;
 END IF;
END $restricted_store$;
