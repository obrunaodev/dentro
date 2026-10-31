"""Shared persistent registry and job contracts for PostgreSQL and local test storage."""

SCHEMA = '''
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
'''
