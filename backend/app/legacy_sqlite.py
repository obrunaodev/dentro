"""Explicit compatibility adapter for old SQLite files; never selected by runtime configuration."""
import os
import sqlite3
from pathlib import Path
from contextlib import contextmanager
from .repository import Repository
from .platform_schema import SCHEMA as PLATFORM_SCHEMA
from .page_validation_schema import SQLITE_ENROLLMENT_SCHEMA
from .document_reference_schema import SCHEMA as DOCUMENT_REFERENCE_SCHEMA, SQLITE as SQLITE_DOCUMENT_REFERENCES
from .ingestion_selection_schema import SCHEMA as SELECTION_SCHEMA
from .ingestion_continuity_schema import SCHEMA as CONTINUITY_SCHEMA
from .ingestion_retirement_schema import SCHEMA as RETIREMENT_SCHEMA


class LegacySQLiteRepository(Repository):
    """Open a legacy file explicitly for migration fixtures and compatibility tooling."""
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        os.chmod(path, 0o600)
        with self.connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user', profile_text TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    digest TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL, FOREIGN KEY(user_id) REFERENCES users(id)
                );
                CREATE TABLE IF NOT EXISTS user_region_preferences (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id), payload TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_collection_sources (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id), payload TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS collection_refresh_requests (
                    user_id INTEGER NOT NULL REFERENCES users(id), source_id TEXT NOT NULL,
                    requested_at TEXT NOT NULL, completed_at TEXT, PRIMARY KEY(user_id,source_id)
                );
                CREATE TABLE IF NOT EXISTS opportunities (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL, category TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS opportunity_versions (
                    id INTEGER PRIMARY KEY, opportunity_id TEXT NOT NULL REFERENCES opportunities(id),
                    payload TEXT NOT NULL, category TEXT NOT NULL, recorded_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS saved (
                    user_id INTEGER NOT NULL, opportunity_id TEXT NOT NULL,
                    PRIMARY KEY (user_id, opportunity_id),
                    FOREIGN KEY(user_id) REFERENCES users(id),
                    FOREIGN KEY(opportunity_id) REFERENCES opportunities(id)
                );
                CREATE TABLE IF NOT EXISTS source_offsets (
                    source_id TEXT PRIMARY KEY, next_offset INTEGER NOT NULL, generation INTEGER NOT NULL DEFAULT 0,
                    search_cursor TEXT
                );
                CREATE TABLE IF NOT EXISTS source_runs (
                    id INTEGER PRIMARY KEY, source_id TEXT NOT NULL, status TEXT NOT NULL,
                    checked_at TEXT NOT NULL, result TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS source_run_focus ON source_runs(json_extract(result, '$.focus_opportunity_id'));
                CREATE INDEX IF NOT EXISTS source_run_reclassification ON source_runs
                    (CAST(json_extract(result, '$.reclassified_observation_id') AS TEXT),
                     CAST(json_extract(result, '$.extraction_archive_key') AS TEXT));
                CREATE TABLE IF NOT EXISTS source_observations (
                    run_id INTEGER NOT NULL, payload TEXT NOT NULL,
                    FOREIGN KEY(run_id) REFERENCES source_runs(id)
                );
                CREATE INDEX IF NOT EXISTS source_observation_url ON source_observations(json_extract(payload, '$.url'));
                CREATE INDEX IF NOT EXISTS source_observation_focus ON source_observations(json_extract(payload, '$.focus_opportunity_id'));
                CREATE TABLE IF NOT EXISTS opportunity_evidence (
                    opportunity_id TEXT NOT NULL REFERENCES opportunities(id), observation_id INTEGER NOT NULL,
                    relationship TEXT NOT NULL, notice_id TEXT, notice_url TEXT, notice_sha256 TEXT,
                    institution TEXT, document_kind TEXT, notice_text_sha256 TEXT, PRIMARY KEY(opportunity_id,observation_id)
                );
                CREATE INDEX IF NOT EXISTS opportunity_evidence_url ON opportunity_evidence(notice_url);
                CREATE INDEX IF NOT EXISTS opportunity_evidence_hash ON opportunity_evidence(notice_sha256);
                CREATE TABLE IF NOT EXISTS opportunity_aliases (
                    alias_id TEXT PRIMARY KEY REFERENCES opportunities(id), canonical_id TEXT NOT NULL REFERENCES opportunities(id),
                    proof TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_document_versions (
                    source_id TEXT NOT NULL, url TEXT NOT NULL, sha256 TEXT NOT NULL,
                    run_id INTEGER NOT NULL REFERENCES source_runs(id), PRIMARY KEY (source_id, url)
                );
                CREATE TABLE IF NOT EXISTS source_document_changes (
                    id INTEGER PRIMARY KEY, source_id TEXT NOT NULL, run_id INTEGER NOT NULL REFERENCES source_runs(id),
                    url TEXT NOT NULL, change TEXT NOT NULL, previous_sha256 TEXT, sha256 TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_document_retries (
                    source_id TEXT NOT NULL, url TEXT NOT NULL, attempts INTEGER NOT NULL,
                    next_retry_at TEXT NOT NULL, last_failed_at TEXT NOT NULL, last_error TEXT NOT NULL,
                    run_id INTEGER NOT NULL REFERENCES source_runs(id), PRIMARY KEY (source_id, url)
                );
                CREATE TABLE IF NOT EXISTS source_linked_offsets (
                    source_id TEXT NOT NULL, parent_url TEXT NOT NULL, next_offset INTEGER NOT NULL,
                    discovery_cursor TEXT, updated_run_id INTEGER REFERENCES source_runs(id), PRIMARY KEY (source_id, parent_url)
                );
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL,
                    path TEXT NOT NULL, pages TEXT NOT NULL DEFAULT '[]',
                    extraction_status TEXT NOT NULL DEFAULT 'awaiting_extraction',
                    FOREIGN KEY(user_id) REFERENCES users(id)
                );
            ''')
            columns = {row[1] for row in db.execute('PRAGMA table_info(source_offsets)')}
            if 'generation' not in columns:
                db.execute('ALTER TABLE source_offsets ADD COLUMN generation INTEGER NOT NULL DEFAULT 0')
            if 'search_cursor' not in columns:
                db.execute('ALTER TABLE source_offsets ADD COLUMN search_cursor TEXT')
            linked_columns = {row[1] for row in db.execute('PRAGMA table_info(source_linked_offsets)')}
            if 'discovery_cursor' not in linked_columns:
                db.execute('ALTER TABLE source_linked_offsets ADD COLUMN discovery_cursor TEXT')
            if 'updated_run_id' not in linked_columns:
                db.execute('ALTER TABLE source_linked_offsets ADD COLUMN updated_run_id INTEGER REFERENCES source_runs(id)')
            evidence_columns = {row[1] for row in db.execute('PRAGMA table_info(opportunity_evidence)')}
            if 'notice_text_sha256' not in evidence_columns:
                db.execute('ALTER TABLE opportunity_evidence ADD COLUMN notice_text_sha256 TEXT')
            db.execute('CREATE INDEX IF NOT EXISTS opportunity_evidence_text ON opportunity_evidence(notice_text_sha256)')
            db.executescript(PLATFORM_SCHEMA)
            db.executescript(SQLITE_ENROLLMENT_SCHEMA)
            db.executescript('BEGIN;\n' + DOCUMENT_REFERENCE_SCHEMA + SQLITE_DOCUMENT_REFERENCES + SELECTION_SCHEMA + CONTINUITY_SCHEMA + RETIREMENT_SCHEMA + '\nCOMMIT;')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        try:
            with db:
                yield db
        finally:
            db.close()

