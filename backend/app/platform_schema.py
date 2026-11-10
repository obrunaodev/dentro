"""Shared persistent registry and job contracts for PostgreSQL and local test storage."""
from .ingestion_schema import SCHEMA as INGESTION_SCHEMA
from .page_validation_schema import UNIT_SCHEMA as PAGE_VALIDATION_UNIT_SCHEMA

SCHEMA = '''
CREATE TABLE IF NOT EXISTS contest_workspaces (
    id TEXT PRIMARY KEY, identity_key TEXT UNIQUE NOT NULL, payload TEXT NOT NULL, updated_at BIGINT NOT NULL,
    processing_state TEXT NOT NULL DEFAULT 'queued', processing_started_at BIGINT NOT NULL DEFAULT 0,
    reconciled_at BIGINT NOT NULL DEFAULT 0, canonical_id TEXT
);
CREATE TABLE IF NOT EXISTS workspace_publications (
    workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id), url TEXT NOT NULL, source_id TEXT NOT NULL,
    observation_id BIGINT NOT NULL, published_at TEXT, PRIMARY KEY(workspace_id,url,source_id)
);
CREATE INDEX IF NOT EXISTS workspace_publication_origin ON workspace_publications(source_id,url);
CREATE TABLE IF NOT EXISTS workspace_documents (
    workspace_id TEXT NOT NULL REFERENCES contest_workspaces(id), url TEXT NOT NULL, kind TEXT NOT NULL,
    priority INTEGER NOT NULL, archive_key TEXT, metadata TEXT NOT NULL, updated_at BIGINT NOT NULL,
    PRIMARY KEY(workspace_id,url)
);
CREATE INDEX IF NOT EXISTS workspace_document_archive ON workspace_documents(archive_key);
CREATE INDEX IF NOT EXISTS workspace_document_url ON workspace_documents(url);
CREATE TABLE IF NOT EXISTS workspace_triage (
    archive_key TEXT PRIMARY KEY, payload TEXT NOT NULL, status TEXT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace_scan (
    id INTEGER PRIMARY KEY CHECK(id=1), source_id TEXT NOT NULL, url TEXT NOT NULL, complete INTEGER NOT NULL
);
INSERT INTO workspace_scan VALUES(1,'','',0) ON CONFLICT(id) DO NOTHING;
CREATE TABLE IF NOT EXISTS contest_candidates (
    source_id TEXT NOT NULL, url TEXT NOT NULL, payload TEXT NOT NULL,
    action TEXT NOT NULL, reason TEXT NOT NULL,
    first_seen_run BIGINT NOT NULL REFERENCES source_runs(id),
    last_seen_run BIGINT NOT NULL REFERENCES source_runs(id),
    PRIMARY KEY(source_id,url)
);
CREATE INDEX IF NOT EXISTS contest_candidate_decision ON contest_candidates(action,reason);
CREATE TABLE IF NOT EXISTS linked_resources (
    resource_key TEXT PRIMARY KEY, source_id TEXT NOT NULL, url TEXT NOT NULL,
    document TEXT, checked_at BIGINT NOT NULL DEFAULT 0, UNIQUE(source_id,url)
);
CREATE TABLE IF NOT EXISTS linked_resource_origins (
    origin_key TEXT PRIMARY KEY, resource_key TEXT NOT NULL REFERENCES linked_resources(resource_key),
    observation_id BIGINT NOT NULL, publication_url TEXT NOT NULL, parent_url TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS linked_resource_url ON linked_resources(url,resource_key);
CREATE INDEX IF NOT EXISTS linked_resource_origin_resource ON linked_resource_origins(resource_key);
CREATE TABLE IF NOT EXISTS catalog_dirty (
    opportunity_id TEXT PRIMARY KEY REFERENCES opportunities(id), generation BIGINT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_records (
    opportunity_id TEXT PRIMARY KEY REFERENCES opportunities(id), generation BIGINT NOT NULL,
    payload TEXT, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_state (
    id INTEGER PRIMARY KEY CHECK(id=1), revision BIGINT NOT NULL DEFAULT 0,
    published_revision BIGINT NOT NULL DEFAULT 0, last_published_at BIGINT NOT NULL DEFAULT 0,
    initialized INTEGER NOT NULL DEFAULT 0, calendar_day TEXT NOT NULL DEFAULT ''
);
INSERT INTO catalog_state(id) VALUES(1) ON CONFLICT(id) DO NOTHING;

CREATE TABLE IF NOT EXISTS collection_manifests (
    run_id BIGINT PRIMARY KEY REFERENCES source_runs(id), source_id TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS collection_manifest_source ON collection_manifests(source_id,run_id);
CREATE TABLE IF NOT EXISTS collection_resources (
    source_id TEXT NOT NULL, url TEXT NOT NULL, parent_url TEXT NOT NULL,
    resource_id TEXT NOT NULL, kind TEXT NOT NULL, first_seen_run BIGINT NOT NULL REFERENCES source_runs(id),
    last_seen_run BIGINT NOT NULL REFERENCES source_runs(id), sha256 TEXT, archive_key TEXT,
    PRIMARY KEY(source_id,url,parent_url)
);

CREATE INDEX IF NOT EXISTS source_document_version_digest ON source_document_versions(sha256,run_id);
CREATE INDEX IF NOT EXISTS source_observation_run ON source_observations(run_id);
CREATE INDEX IF NOT EXISTS source_run_source_clock ON source_runs(source_id,checked_at);
CREATE TABLE IF NOT EXISTS coverage_snapshots (
    id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS document_processing (
    digest TEXT PRIMARY KEY, policy_version INTEGER NOT NULL, state TEXT NOT NULL,
    total_pages INTEGER NOT NULL, byte_size BIGINT NOT NULL, validation TEXT NOT NULL,
    updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS document_page_versions (
    digest TEXT NOT NULL, page INTEGER NOT NULL, stage TEXT NOT NULL,
    policy_version INTEGER NOT NULL, payload TEXT NOT NULL, validation TEXT NOT NULL,
    created_at BIGINT NOT NULL, PRIMARY KEY(digest,page,stage,policy_version)
);
CREATE TABLE IF NOT EXISTS document_fact_requests (
    archive_key TEXT PRIMARY KEY, job_key TEXT NOT NULL, requested_revision TEXT NOT NULL, completed_revision TEXT,
    assessment_version INTEGER NOT NULL, updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS document_origins (
    digest TEXT NOT NULL, archive_key TEXT NOT NULL, url TEXT NOT NULL, publication_url TEXT NOT NULL,
    PRIMARY KEY(digest,archive_key,url,publication_url)
);
CREATE INDEX IF NOT EXISTS document_processing_state ON document_processing(state,updated_at);
CREATE TABLE IF NOT EXISTS passage_embeddings (
    model TEXT NOT NULL, text_sha256 TEXT NOT NULL, vector TEXT NOT NULL,
    PRIMARY KEY(model,text_sha256)
);
CREATE TABLE IF NOT EXISTS extraction_documents (
    archive_key TEXT PRIMARY KEY, job_key TEXT UNIQUE NOT NULL, document TEXT NOT NULL, status TEXT NOT NULL,
    readable_pages INTEGER NOT NULL DEFAULT 0, total_pages INTEGER,
    processed_pages INTEGER NOT NULL DEFAULT 0,
    unresolved_pages TEXT NOT NULL DEFAULT '[]', updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS extraction_scan (
    id INTEGER PRIMARY KEY CHECK(id=1), observation_id BIGINT NOT NULL
);
INSERT INTO extraction_scan(id,observation_id) VALUES(1,0) ON CONFLICT(id) DO NOTHING;
CREATE TABLE IF NOT EXISTS reference_datasets (
    name TEXT PRIMARY KEY, payload TEXT NOT NULL, imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS registry_sources (
    id TEXT PRIMARY KEY, jurisdiction TEXT NOT NULL, branch TEXT NOT NULL,
    state TEXT, municipality_id TEXT, url TEXT NOT NULL, payload TEXT NOT NULL,
    authority_status TEXT NOT NULL DEFAULT 'seeded',
    revision INTEGER NOT NULL DEFAULT 1, next_check_at BIGINT NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS registry_source_scope ON registry_sources(jurisdiction,state,municipality_id,branch);
CREATE INDEX IF NOT EXISTS registry_source_url ON registry_sources(url,jurisdiction,branch,state,municipality_id);
CREATE TABLE IF NOT EXISTS registry_source_revisions (
    source_id TEXT NOT NULL REFERENCES registry_sources(id), revision INTEGER NOT NULL,
    payload TEXT NOT NULL, reason TEXT NOT NULL, recorded_at TEXT NOT NULL,
    PRIMARY KEY(source_id,revision)
);
CREATE TABLE IF NOT EXISTS registry_territories (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS registry_imports (
    digest TEXT PRIMARY KEY, imported_at TEXT NOT NULL, summary TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS worker_jobs (
    id TEXT PRIMARY KEY, job_key TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
    payload TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('queued','running','succeeded','dead','cancelled')),
    priority INTEGER NOT NULL DEFAULT 0, available_at BIGINT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL,
    lease_token TEXT, lease_until BIGINT, last_error TEXT,
    created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS worker_job_dispatch ON worker_jobs(kind,state,available_at,priority);
CREATE INDEX IF NOT EXISTS worker_job_expiry ON worker_jobs(state,lease_until);
CREATE TABLE IF NOT EXISTS discovery_targets (
    id TEXT PRIMARY KEY, payload TEXT NOT NULL, status TEXT NOT NULL,
    next_check_at BIGINT NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
    result TEXT, updated_at BIGINT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS discovery_target_due ON discovery_targets(next_check_at,status);
CREATE TABLE IF NOT EXISTS discovery_attempts (
    id TEXT PRIMARY KEY, target_id TEXT NOT NULL REFERENCES discovery_targets(id),
    result TEXT NOT NULL, recorded_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_validation_tasks (
    source_id TEXT PRIMARY KEY REFERENCES registry_sources(id),
    next_check_at BIGINT NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS discovery_provider_state (
    provider_key TEXT PRIMARY KEY, next_allowed_at BIGINT NOT NULL,
    failures INTEGER NOT NULL DEFAULT 0, last_status INTEGER, last_error TEXT,
    updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS discovery_provider_cache (
    query_key TEXT PRIMARY KEY, body TEXT NOT NULL, fetched_at BIGINT NOT NULL
);
'''

SCHEMA += INGESTION_SCHEMA + PAGE_VALIDATION_UNIT_SCHEMA
