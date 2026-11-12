"""Additive storage for immutable page candidates and validation decisions."""

SCHEMA = '''
INSERT INTO ingestion_schema_versions VALUES (47,'immutable page validation records') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS page_validation_candidates (
    id TEXT PRIMARY KEY, document_sha256 TEXT NOT NULL, page INTEGER NOT NULL CHECK(page>0),
    stage TEXT NOT NULL CHECK(stage IN ('native','layout','ocr','vision')),
    payload TEXT NOT NULL, extractor_revision TEXT NOT NULL, extractor_config_sha256 TEXT NOT NULL,
    UNIQUE(id,document_sha256,page)
);
CREATE TABLE IF NOT EXISTS page_validation_policies (
    id TEXT PRIMARY KEY, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS page_validation_decisions (
    id TEXT PRIMARY KEY, evaluation_key TEXT UNIQUE NOT NULL, candidate_id TEXT NOT NULL,
    document_sha256 TEXT NOT NULL, page INTEGER NOT NULL, policy_id TEXT NOT NULL REFERENCES page_validation_policies(id),
    dependencies TEXT NOT NULL, outcome TEXT NOT NULL CHECK(outcome IN ('accepted','rejected','unresolved')),
    reason TEXT NOT NULL, result TEXT NOT NULL,
    FOREIGN KEY(candidate_id,document_sha256,page) REFERENCES page_validation_candidates(id,document_sha256,page),
    UNIQUE(id,candidate_id,document_sha256,page,policy_id)
);
CREATE TABLE IF NOT EXISTS page_validation_selections (
    document_sha256 TEXT NOT NULL, page INTEGER NOT NULL, policy_id TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK(generation>0), candidate_id TEXT NOT NULL, decision_id TEXT NOT NULL,
    PRIMARY KEY(document_sha256,page,policy_id),
    FOREIGN KEY(decision_id,candidate_id,document_sha256,page,policy_id)
        REFERENCES page_validation_decisions(id,candidate_id,document_sha256,page,policy_id)
);
'''

SCHEMA += '''
INSERT INTO ingestion_schema_versions VALUES (48,'fenced queued page validation') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS page_validation_requests (
 id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL REFERENCES page_validation_candidates(id),
 policy_id TEXT NOT NULL REFERENCES page_validation_policies(id), snapshot TEXT NOT NULL,
 generation INTEGER NOT NULL CHECK(generation>0)
);
CREATE TABLE IF NOT EXISTS page_validation_outbox (
 id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES page_validation_requests(id),
 generation INTEGER NOT NULL, decision_id TEXT NOT NULL REFERENCES page_validation_decisions(id),
 UNIQUE(request_id,generation)
);
'''

SCHEMA += '''
CREATE TABLE IF NOT EXISTS page_validation_targets (
 slot TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES page_validation_requests(id), generation BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS page_validation_evidence (
 id TEXT PRIMARY KEY, document_sha256 TEXT NOT NULL, page INTEGER NOT NULL, kind TEXT NOT NULL,
 payload TEXT NOT NULL
);
'''

SCHEMA += '''
INSERT INTO ingestion_schema_versions VALUES (49,'shared page validation reader policy') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS page_validation_requirements (
 document_sha256 TEXT PRIMARY KEY, policy_id TEXT NOT NULL REFERENCES page_validation_policies(id)
);
'''

SCHEMA += '''
INSERT INTO ingestion_schema_versions VALUES (53,'retained legacy validation migration') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS page_validation_legacy_pages (
 id TEXT PRIMARY KEY, document_sha256 TEXT NOT NULL, page INTEGER NOT NULL, stage TEXT NOT NULL,
 extraction_policy INTEGER NOT NULL, legacy_policy_id TEXT NOT NULL REFERENCES page_validation_policies(id),
 payload TEXT NOT NULL, validation TEXT NOT NULL, reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS page_validation_legacy_document ON page_validation_legacy_pages(document_sha256,page);
'''

# Act bindings depend on ingestion tables; the standalone validation store stays independent.
UNIT_SCHEMA = '''
INSERT INTO ingestion_schema_versions VALUES (50,'decision-bound isolated act references') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ingestion_unit_validation_refs (
 association_id TEXT NOT NULL, generation BIGINT NOT NULL, page INTEGER NOT NULL,
 document_sha256 TEXT NOT NULL, policy_id TEXT NOT NULL, candidate_id TEXT NOT NULL,
 decision_id TEXT NOT NULL, selection_generation BIGINT NOT NULL,
 PRIMARY KEY(association_id,generation,page),
 FOREIGN KEY(association_id,generation,page) REFERENCES ingestion_unit_page_refs(association_id,generation,page),
 FOREIGN KEY(decision_id,candidate_id,document_sha256,page,policy_id)
  REFERENCES page_validation_decisions(id,candidate_id,document_sha256,page,policy_id)
);
'''


UNIT_SCHEMA += """
INSERT INTO ingestion_schema_versions VALUES (51,'decision-bound gazette pages') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS gazette_page_validation_refs (
 index_id TEXT NOT NULL REFERENCES gazette_indexing(id), generation BIGINT NOT NULL, page INTEGER NOT NULL,
 document_sha256 TEXT NOT NULL, policy_id TEXT NOT NULL, candidate_id TEXT NOT NULL, decision_id TEXT NOT NULL,
 PRIMARY KEY(index_id,generation,page),
 FOREIGN KEY(decision_id,candidate_id,document_sha256,page,policy_id)
  REFERENCES page_validation_decisions(id,candidate_id,document_sha256,page,policy_id)
);
"""


UNIT_SCHEMA += """
INSERT INTO ingestion_schema_versions VALUES (52,'bounded validation outbox delivery') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS page_validation_deliveries (
 event_id TEXT PRIMARY KEY REFERENCES page_validation_outbox(id),
 phase TEXT NOT NULL CHECK(phase IN ('workspaces','facts','indexes','complete')),
 cursor TEXT NOT NULL, retry_after BIGINT NOT NULL DEFAULT 0, last_error TEXT, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS page_validation_projection_targets (
 event_id TEXT NOT NULL REFERENCES page_validation_outbox(id), workspace_id TEXT NOT NULL,
 target_generation BIGINT NOT NULL, required_published_revision BIGINT, PRIMARY KEY(event_id,workspace_id)
);
CREATE TABLE IF NOT EXISTS page_validation_index_targets (
 event_id TEXT NOT NULL REFERENCES page_validation_outbox(id), index_id TEXT NOT NULL REFERENCES gazette_indexing(id),
 PRIMARY KEY(event_id,index_id)
);
"""

UNIT_SCHEMA += """
CREATE TABLE IF NOT EXISTS page_validation_workspace_versions (
 workspace_id TEXT NOT NULL, document_sha256 TEXT NOT NULL, stamp TEXT NOT NULL,
 target_generation BIGINT NOT NULL, PRIMARY KEY(workspace_id,document_sha256,stamp)
);
"""

UNIT_SCHEMA += """
CREATE TABLE IF NOT EXISTS page_validation_fact_targets (
 association_id TEXT PRIMARY KEY, retry_after BIGINT NOT NULL DEFAULT 0,
 last_error TEXT, updated_at BIGINT NOT NULL
);
"""

UNIT_SCHEMA += """
CREATE INDEX IF NOT EXISTS page_validation_delivery_due ON page_validation_deliveries(phase,retry_after,updated_at,event_id);
CREATE INDEX IF NOT EXISTS page_validation_target_workspace ON page_validation_projection_targets(workspace_id,target_generation,required_published_revision);
CREATE INDEX IF NOT EXISTS page_validation_fact_due ON page_validation_fact_targets(retry_after,updated_at,association_id);
"""

UNIT_SCHEMA += '''
CREATE TABLE IF NOT EXISTS page_validation_job_migrations (
 old_job_id TEXT PRIMARY KEY REFERENCES worker_jobs(id), replacement_request_id TEXT NOT NULL
 REFERENCES page_validation_requests(id), reason TEXT NOT NULL
);
'''

SCHEMA += """
INSERT INTO ingestion_schema_versions VALUES (54,'public CPU validation ingress') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS page_validation_ingress_gaps (
 document_sha256 TEXT NOT NULL, page INTEGER NOT NULL, reason TEXT NOT NULL,
 candidate_id TEXT NOT NULL REFERENCES page_validation_candidates(id), PRIMARY KEY(document_sha256,page)
);
"""

UNIT_SCHEMA += """
INSERT INTO ingestion_schema_versions VALUES (55,'model output validation handoffs') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS page_validation_model_history (
 id TEXT PRIMARY KEY, document_sha256 TEXT NOT NULL, page INTEGER NOT NULL,
 payload TEXT NOT NULL, validation TEXT NOT NULL, created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS page_validation_model_deliveries (
 job_id TEXT PRIMARY KEY REFERENCES worker_jobs(id), request_id TEXT NOT NULL REFERENCES page_validation_requests(id),
 delivered INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS page_validation_model_due ON page_validation_model_deliveries(delivered,job_id);
"""

SCHEMA += """
INSERT INTO ingestion_schema_versions VALUES (56,'prevent lost policy legacy fallback') ON CONFLICT DO NOTHING;
CREATE INDEX IF NOT EXISTS page_validation_candidate_document ON page_validation_candidates(document_sha256);
CREATE TABLE IF NOT EXISTS page_validation_enrollments (
 document_sha256 TEXT PRIMARY KEY
);
INSERT INTO page_validation_enrollments
 SELECT document_sha256 FROM page_validation_requirements WHERE true ON CONFLICT DO NOTHING;
INSERT INTO page_validation_enrollments
 SELECT DISTINCT document_sha256 FROM page_validation_candidates WHERE true ON CONFLICT DO NOTHING;
"""

# Requirements can precede candidates. Record enrollment at the database boundary
# so every writer preserves the no-return-to-legacy invariant in the same transaction.
# SQLite's outer UPSERT can override a trigger's OR IGNORE; an existence guard
# avoids duplicate inserts during legitimate policy updates.
SQLITE_ENROLLMENT_SCHEMA = """
CREATE TRIGGER IF NOT EXISTS page_validation_mark_inserted
AFTER INSERT ON page_validation_requirements BEGIN
 INSERT INTO page_validation_enrollments SELECT NEW.document_sha256
  WHERE NOT EXISTS (SELECT 1 FROM page_validation_enrollments WHERE document_sha256=NEW.document_sha256);
END;
CREATE TRIGGER IF NOT EXISTS page_validation_mark_updated
AFTER UPDATE ON page_validation_requirements BEGIN
 INSERT INTO page_validation_enrollments SELECT NEW.document_sha256
  WHERE NOT EXISTS (SELECT 1 FROM page_validation_enrollments WHERE document_sha256=NEW.document_sha256);
END;
"""

POSTGRES_ENROLLMENT_SCHEMA = """
DO $enrollment$
DECLARE namespace TEXT := current_schema();
BEGIN
 EXECUTE format($definition$
 CREATE OR REPLACE FUNCTION %I.page_validation_mark_enrolled() RETURNS trigger
 LANGUAGE plpgsql AS $body$
 BEGIN
  EXECUTE format('INSERT INTO %%I.page_validation_enrollments VALUES ($1) ON CONFLICT DO NOTHING',TG_TABLE_SCHEMA)
   USING NEW.document_sha256;
  RETURN NEW;
 END;
 $body$
 $definition$,namespace);
 IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='page_validation_mark_enrolled'
   AND tgrelid=to_regclass(format('%I.page_validation_requirements',namespace))) THEN
  EXECUTE format('CREATE TRIGGER page_validation_mark_enrolled AFTER INSERT OR UPDATE ON %I.page_validation_requirements
   FOR EACH ROW EXECUTE FUNCTION %I.page_validation_mark_enrolled()',namespace,namespace);
 END IF;
END $enrollment$;
"""
