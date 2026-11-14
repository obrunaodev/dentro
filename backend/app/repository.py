"""Development-only SQLite adapter; production requires PostgreSQL."""
import json
import hashlib
import os
from contextlib import contextmanager
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from dataclasses import asdict, replace
from pathlib import Path

from .domain import Opportunity, publication_category
from .assessment import (assess_observation, automatic_id, automatic_opportunity, normalized,
                         observation_identity, publication_identity)
from .evidence_text import opening_document
from .notice_details import canonical_notice_id, document_notice_matches, notice_identifier
from .notice_identity import complete_notice_text_hash
from .security import hash_password, token_digest, verify_password
from .source_text import normalize_source_result
from .publication_storage import encode_source_record
from .catalog_metadata import institution_aliases, public_lifecycle
from .catalog_window import contest_age
from .regions import empty_preferences, validate_preferences, research_configured
from .publication_facts import merge_unchanged_notice
from collectors.catalog_scope import outside_catalog_window
from collectors.authority import compact_authority_evidence
from .platform_schema import SCHEMA as PLATFORM_SCHEMA
from .page_validation_schema import SQLITE_ENROLLMENT_SCHEMA
from .ingestion_selection_schema import SCHEMA as SELECTION_SCHEMA
from .ingestion_continuity_schema import SCHEMA as CONTINUITY_SCHEMA
from .document_reference_schema import SCHEMA as DOCUMENT_REFERENCE_SCHEMA, SQLITE as SQLITE_DOCUMENT_REFERENCES


def _utc_timestamp(value):
    checked = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return checked.replace(tzinfo=timezone.utc) if checked.tzinfo is None else checked


class LocalRepository:
    """Persist local users, sessions, documents, and reviewed catalog records."""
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
            db.executescript('BEGIN;\n' + DOCUMENT_REFERENCE_SCHEMA + SQLITE_DOCUMENT_REFERENCES + SELECTION_SCHEMA + CONTINUITY_SCHEMA + '\nCOMMIT;')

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

    def create_user(self, username: str, password: str, role: str = 'user') -> int:
        with self.connection() as db:
            cursor = db.execute('INSERT INTO users(username,password_hash,role) VALUES (?,?,?)',
                                (username, hash_password(password), role))
            return cursor.lastrowid

    def user_exists(self, username: str) -> bool:
        with self.connection() as db:
            return db.execute('SELECT 1 FROM users WHERE username=?', (username,)).fetchone() is not None

    def login(self, username: str, password: str) -> str | None:
        with self.connection() as db:
            user = db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
            if not user or not verify_password(password, user['password_hash']):
                return None
            token = secrets.token_urlsafe(32)
            db.execute('INSERT INTO sessions VALUES (?,?,?)',
                       (token_digest(token), user['id'], int(time.time()) + 86400))
            return token

    def session_user(self, token: str) -> dict | None:
        with self.connection() as db:
            row = db.execute('''SELECT users.id,users.username,users.role FROM sessions
                JOIN users ON users.id=sessions.user_id
                WHERE sessions.digest=? AND sessions.expires_at>?''',
                (token_digest(token), int(time.time()))).fetchone()
            return dict(row) if row else None

    def logout(self, token: str) -> None:
        with self.connection() as db:
            db.execute('DELETE FROM sessions WHERE digest=?', (token_digest(token),))

    def get_profile(self, user_id: int) -> str:
        with self.connection() as db:
            return db.execute('SELECT profile_text FROM users WHERE id=?', (user_id,)).fetchone()[0]

    def set_profile(self, user_id: int, text: str) -> None:
        with self.connection() as db:
            db.execute('UPDATE users SET profile_text=? WHERE id=?', (text, user_id))

    def get_region_preferences(self, user_id: int) -> dict:
        """Read the authenticated owner's saved search without an imposed default region."""
        with self.connection() as db:
            row = db.execute('SELECT payload,updated_at FROM user_region_preferences WHERE user_id=?',
                             (user_id,)).fetchone()
        if row is None:
            return empty_preferences()
        payload = json.loads(row['payload'])
        payload = {**{key: [] for key in ('branches', 'search_terms', 'role_terms')}, **payload}
        return {**payload, 'configured': bool(research_configured(payload)), 'updated_at': row['updated_at']}

    def set_region_preferences(self, user_id: int, payload: dict) -> dict:
        """Persist bounded, canonical settings independently for each account."""
        validate_preferences(payload, require_research=True)
        stored = {key: payload.get(key, []) for key in ('scopes', 'states', 'branches', 'search_terms', 'role_terms')}
        updated_at = datetime.now(timezone.utc).isoformat()
        with self.connection() as db:
            db.execute('''INSERT INTO user_region_preferences(user_id,payload,updated_at) VALUES (?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at''',
                (user_id, json.dumps(stored, ensure_ascii=False), updated_at))
        return {**stored, 'configured': bool(research_configured(stored)), 'updated_at': updated_at}

    def get_collection_sources(self, user_id: int) -> list[dict]:
        """Read only the authenticated owner's submitted source definitions."""
        with self.connection() as db:
            row = db.execute('SELECT payload FROM user_collection_sources WHERE user_id=?', (user_id,)).fetchone()
        from .source_registry import SourceRegistry
        return SourceRegistry(self).resolve(json.loads(row['payload'])) if row is not None else []

    def set_collection_sources(self, user_id: int, sources: list[dict]) -> list[dict]:
        """Validate and persist user-owned sources without creating publisher defaults."""
        from collectors.registry import validate_source
        if not isinstance(sources, list) or len(sources) > 100:
            raise ValueError('Informe até 100 fontes por conta.')
        preferences = self.get_region_preferences(user_id)
        if sources and not preferences['configured']:
            raise ValueError('Salve primeiro as regiões, poderes e termos da pesquisa.')
        canonical = [validate_source(source) for source in sources]
        from .source_registry import SourceRegistry
        registry = SourceRegistry(self)
        for submitted, definition in zip(sources, canonical):
            if 'registry_id' not in submitted:
                continue
            if not isinstance(submitted['registry_id'], str):
                raise ValueError('Identidade de fonte inválida.')
            entry = registry.get(submitted['registry_id'])
            if entry is None or entry['definition'] is None or validate_source(entry['definition'])['id'] != definition['id']:
                raise ValueError('A configuração da fonte mudou. Consulte o inventário novamente.')
            definition['registry_id'] = submitted['registry_id']
        if len({source['id'] for source in canonical}) != len(canonical):
            raise ValueError('As fontes não podem ser repetidas.')
        for source in canonical:
            self._validate_source_scope(source, preferences)
        with self.connection() as db:
            db.execute('''INSERT INTO user_collection_sources(user_id,payload,updated_at) VALUES (?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at''',
                (user_id, json.dumps(canonical, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
        return canonical

    def _validate_source_scope(self, source, preferences):
        if source['jurisdiction'] not in preferences['scopes'] or source['branch'] not in preferences['branches']:
            raise ValueError('A esfera e o poder da fonte devem pertencer à pesquisa salva.')
        geography = source['geography']
        if source['jurisdiction'] == 'federal':
            return
        state = next((state for state in preferences['states'] if state['code'] == geography['state']), None)
        if state is None:
            raise ValueError('O estado da fonte deve pertencer à pesquisa salva.')
        if source['jurisdiction'] == 'municipal' and not any(
                city['id'] == geography['municipality_id'] for city in state['cities']):
            raise ValueError('O município da fonte deve pertencer à pesquisa salva.')

    def active_region_preferences(self) -> list[dict]:
        """Return configured owners and their bounded searches for crawler scheduling."""
        with self.connection() as db:
            rows = db.execute('SELECT user_id,payload,updated_at FROM user_region_preferences ORDER BY user_id').fetchall()
        configured = []
        for row in rows:
            payload = json.loads(row['payload'])
            if research_configured(payload):
                configured.append({'user_id': row['user_id'], **payload, 'updated_at': row['updated_at'],
                                   'sources': self.get_collection_sources(row['user_id'])})
        return configured

    def queue_collection_refresh(self, user_id: int, source_ids: list[str]) -> None:
        """Persist forced collection requests so workers can resume after a restart."""
        if not isinstance(source_ids, list) or any(not isinstance(source, str) or not source or len(source) > 200
                                                   for source in source_ids):
            raise ValueError('Informe fontes de coleta válidas.')
        requested_at = datetime.now(timezone.utc).isoformat()
        with self.connection() as db:
            db.executemany('''INSERT INTO collection_refresh_requests(user_id,source_id,requested_at,completed_at)
                VALUES (?,?,?,NULL) ON CONFLICT(user_id,source_id) DO UPDATE SET
                requested_at=excluded.requested_at,completed_at=NULL''',
                [(user_id, source, requested_at) for source in dict.fromkeys(source_ids)])

    def pending_collection_refreshes(self) -> list[dict]:
        """Read uncompleted user refresh requests without exposing them in public snapshots."""
        with self.connection() as db:
            rows = db.execute('''SELECT user_id,source_id,requested_at FROM collection_refresh_requests
                WHERE completed_at IS NULL ORDER BY requested_at,user_id,source_id''').fetchall()
        return [dict(row) for row in rows]

    def complete_collection_refresh(self, source_id: str, through: str) -> None:
        """Acknowledge only requests that existed before the completed worker attempt."""
        if not isinstance(source_id, str) or not source_id or not isinstance(through, str):
            raise ValueError('Informe uma fonte e um instante de coleta válidos.')
        completed_at = datetime.now(timezone.utc).isoformat()
        through = _utc_timestamp(through).astimezone(timezone.utc).isoformat()
        with self.connection() as db:
            db.execute('''UPDATE collection_refresh_requests SET completed_at=?
                WHERE source_id=? AND requested_at<=? AND completed_at IS NULL''',
                (completed_at, source_id, through))

    def put_reviewed_opportunity(self, item: Opportunity, expected_revision: int | None = None,
                                 automatic: bool = False, job_lease: dict | None = None,
                                 review_replay_revision: int | None = None) -> bool:
        with self.connection() as db:
            # Serialize the check and write to avoid duplicate publication.
            db.execute('BEGIN IMMEDIATE')
            if review_replay_revision is not None:
                if type(review_replay_revision) is not int or review_replay_revision < 0:
                    raise ValueError('Invalid manual review replay revision')
                # Lock in the same pool-before-catalog order as replay and projection.
                if hasattr(db, 'raw'):
                    db.execute('SELECT pg_advisory_xact_lock_shared(74201946)')
                    db.execute('SELECT id FROM catalog_state WHERE id=1 FOR UPDATE').fetchone()
                from .ingestion_replay_guard import replay_review_allowed
                revision = db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
                if revision != review_replay_revision or not replay_review_allowed(db):
                    return False
            if job_lease is not None:
                from .job_queue import verify_lease
                verify_lease(db, job_lease)
            canonical_id = self._canonical_id(db, item.id)
            if canonical_id != item.id:
                if not automatic:
                    return False
                item = replace(item, id=canonical_id)
            proof = None
            if item.observation_id is not None:
                candidate = db.execute('''SELECT source_runs.source_id,source_observations.payload
                    FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
                    WHERE source_observations.rowid=?''', (item.observation_id,)).fetchone()
                if not candidate:
                    return False
                candidate_payload = json.loads(candidate['payload'])
                if automatic:
                    from .legacy_publication_validation import observation_current
                    identity = {'institution': item.institution, 'notice_id': (item.details or {}).get('notice_id')}
                    if not observation_current(db, candidate['source_id'], candidate_payload, identity):
                        return False
                publication = self._matching_publication(db, candidate_payload) if automatic else None
                if publication is not None:
                    item = replace(item, id=publication)
                superseded = automatic and self._archived_document_superseded(db, item, candidate_payload)
                proof = self._notice_proof(candidate['source_id'], candidate_payload)
                matched = self._matching_notice(db, item, proof) if automatic and proof and not item.requires_review else None
                if matched:
                    self._link_opportunity_evidence(db, matched['id'], item.observation_id, 'exact_notice', proof)
                    if json.loads(matched['payload']).get('verification') != 'automatic_evidence':
                        return True
                    item = replace(item, id=matched['id'])
                if superseded:
                    item = replace(item, requires_review=True)
                if self._duplicate_observation(db, item.id, candidate['source_id'], candidate_payload, automatic):
                    return False
            previous = db.execute('SELECT payload,category FROM opportunities WHERE id=?', (item.id,)).fetchone()
            if previous is not None and (json.loads(previous['payload']).get('details') or {}).get('ingestion_version') == 2:
                # A legacy assessment cannot replace a v2 record assembled from scoped owned evidence.
                return False
            if automatic:
                if previous:
                    current = json.loads(previous['payload'])
                    if current.get('verification') != 'automatic_evidence':
                        return False
                    item = merge_unchanged_notice(current, item)
                    stable = self._stable_notice_proof(db, item.id)
                    if stable and not item.requires_review and (proof is None or stable.get('ambiguous') or
                            canonical_notice_id(proof['notice_id']) != canonical_notice_id(stable['notice_id'])):
                        return False
                    if stable and proof and (stable.get('ambiguous') or
                            canonical_notice_id(proof['notice_id']) != canonical_notice_id(stable['notice_id'])):
                        proof = None
                    restoring = self._restores_notice_identity(db, current, proof, stable)
                    if current.get('observation_id') is not None and item.observation_id is not None:
                        prior_clock = self._observation_clock(db, current['observation_id'])
                        incoming_clock = self._observation_clock(db, item.observation_id)
                        if incoming_clock < prior_clock and not restoring:
                            return False
                    # Fresh fetch IDs alone must not churn published revisions.
                    if {key: value for key, value in current.items() if key != 'observation_id'} == {
                            key: value for key, value in asdict(item).items() if key != 'observation_id'}:
                        db.execute('UPDATE opportunities SET payload=? WHERE id=?',
                                   (json.dumps(asdict(item), ensure_ascii=False), item.id))
                        self._link_opportunity_evidence(db, item.id, item.observation_id, 'primary', proof)
                        return True
                    latest = db.execute('SELECT MAX(id) AS revision FROM opportunity_versions WHERE opportunity_id=?', (item.id,)).fetchone()
                    expected_revision = latest['revision'] or 0
            if previous:
                latest = db.execute('SELECT MAX(id) AS revision FROM opportunity_versions WHERE opportunity_id=?', (item.id,)).fetchone()
                if expected_revision is None or expected_revision != (latest['revision'] or 0):
                    return False
            elif expected_revision is not None:
                return False
            payload = json.dumps(asdict(item), ensure_ascii=False)
            category = publication_category(item)
            if previous and previous['payload'] == payload and previous['category'] == category:
                return True
            recorded_at = datetime.now(timezone.utc).isoformat()
            if previous and not db.execute('SELECT 1 FROM opportunity_versions WHERE opportunity_id=? LIMIT 1', (item.id,)).fetchone():
                db.execute('INSERT INTO opportunity_versions(opportunity_id,payload,category,recorded_at) VALUES (?,?,?,?)',
                           (item.id, previous['payload'], previous['category'], recorded_at))
            db.execute('''INSERT INTO opportunities VALUES (?,?,?)
                ON CONFLICT(id) DO UPDATE SET payload=excluded.payload, category=excluded.category''',
                (item.id, payload, category))
            db.execute('INSERT INTO opportunity_versions(opportunity_id,payload,category,recorded_at) VALUES (?,?,?,?)',
                       (item.id, payload, category, recorded_at))
            if item.observation_id is not None:
                self._link_opportunity_evidence(db, item.id, item.observation_id, 'primary', proof)
            from .catalog_projection import invalidate_catalog
            invalidate_catalog(db, item.id)
            return True

    def _matching_publication(self, db, observation):
        rows = db.execute('''SELECT opportunity_evidence.opportunity_id,source_observations.payload
            FROM opportunity_evidence JOIN source_observations
            ON source_observations.rowid=opportunity_evidence.observation_id
            WHERE json_extract(source_observations.payload, '$.url')=?''', (observation['url'],))
        identity = publication_identity(observation)
        matches = {self._canonical_id(db, row['opportunity_id']) for row in rows
                   if publication_identity(json.loads(row['payload'])) == identity}
        return next(iter(matches)) if len(matches) == 1 else None

    def _stable_notice_proof(self, db, opportunity_id):
        rows = db.execute('''SELECT * FROM opportunity_evidence WHERE opportunity_id=?
            AND notice_id IS NOT NULL ORDER BY observation_id''', (opportunity_id,)).fetchall()
        rows = [row for row in rows if self._proof_matches_origin(db, row)]
        identities = {canonical_notice_id(row['notice_id']) for row in rows} - {None}
        if len(identities) > 1:
            return {'ambiguous': True}
        return next((dict(row) for row in rows if canonical_notice_id(row['notice_id']) in identities), None)

    @staticmethod
    def _proof_matches_origin(db, proof):
        row = db.execute('SELECT payload FROM source_observations WHERE rowid=?', (proof['observation_id'],)).fetchone()
        if row is None:
            return False
        observation = json.loads(row['payload'])
        document = next((doc for doc in observation.get('documents', [])
                         if doc['url'] == proof['notice_url'] or doc.get('act_url') == proof['notice_url']), None)
        if document is None:
            return False
        actual = canonical_notice_id(notice_identifier(document))
        return (actual is not None and actual == canonical_notice_id(proof['notice_id'])
                and document_notice_matches(observation, document) is not False)

    def _restores_notice_identity(self, db, current, incoming, stable):
        if incoming is None or stable is None or stable.get('ambiguous') or not self._same_notice(incoming, stable):
            return False
        observed = db.execute('SELECT payload FROM source_observations WHERE rowid=?', (current.get('observation_id'),)).fetchone()
        if observed is None:
            return False
        document = next((doc for doc in json.loads(observed['payload']).get('documents', [])
                         if doc['url'] == current['source_url'] and doc.get('status') == 'extracted'), None)
        actual = canonical_notice_id(notice_identifier(document)) if document is not None else None
        return actual is not None and actual != canonical_notice_id(stable['notice_id'])

    def _archived_document_superseded(self, db, item, observation):
        document = next((doc for doc in observation.get('documents', []) if doc['url'] == item.source_url), None)
        if document is None:
            return False
        latest = db.execute('''SELECT source_document_versions.sha256,source_runs.checked_at
            FROM source_document_versions JOIN source_runs ON source_runs.id=source_document_versions.run_id
            WHERE url=? ORDER BY source_runs.checked_at DESC,source_runs.id DESC LIMIT 1''', (document['url'],)).fetchone()
        return (latest is not None and latest['sha256'] != document['sha256']
                and _utc_timestamp(latest['checked_at']) > self._observation_clock(db, item.observation_id)[0])

    def _duplicate_observation(self, db, opportunity_id, source_id, candidate, automatic):
        observation_id = self._json_field(db, 'opportunities.payload', 'observation_id')
        rows = db.execute(f'''SELECT source_observations.payload FROM opportunities
            JOIN source_observations ON source_observations.rowid=CAST({observation_id} AS BIGINT)
            JOIN source_runs ON source_runs.id=source_observations.run_id
            WHERE opportunities.id<>? AND source_runs.source_id=?
            AND opportunities.category<>'alias'
            AND json_extract(source_observations.payload, '$.url')=?''', (opportunity_id, source_id, candidate['url']))
        for row in rows:
            existing = json.loads(row['payload'])
            if existing == candidate or automatic and observation_identity(source_id, existing) == observation_identity(source_id, candidate):
                return True
        return False

    @staticmethod
    def _notice_proof(source_id, observation):
        assessment = observation.get('assessment', {})
        if 'contest_identity' in assessment.get('missing', []):
            return None
        details = assessment.get('details')
        if not details or not details.get('notice_id') or not details.get('notice_url') or not details.get('notice_sha256'):
            return None
        from .document_quality import validated_publication_evidence
        document = next((doc for doc in observation.get('documents', [])
                         if doc['url'] == assessment.get('source_url')), None)
        document = validated_publication_evidence(document) if document is not None else None
        if document is None:
            return None
        if document.get('relationship') == 'unassociated' or document_notice_matches(observation, document) is False:
            return None
        if not opening_document(document, normalized):
            return None
        isolated = document.get('kind') == 'gazette_act' and document.get('act_isolated') is True
        if isolated:
            if details['notice_url'] != observation['url'] or details['notice_sha256'] != document.get('act_sha256'):
                return None
        elif not (document.get('kind') in ('edital', 'notice') and details['notice_url'] == document['url']
                  and details['notice_sha256'] == document.get('sha256')
                  and (document.get('media_type') == 'application/pdf' or document['url'].split('?')[0].casefold().endswith('.pdf'))):
            return None
        identity = canonical_notice_id(details['notice_id'])
        if identity is None:
            return None
        return {'notice_id': identity, 'notice_url': details['notice_url'],
                'notice_sha256': details['notice_sha256'], 'institution': ' '.join((observation.get('institution') or '').casefold().split()),
                'document_kind': 'gazette_act' if isolated else 'edital',
                'notice_text_sha256': None if isolated else complete_notice_text_hash(document)}

    def _matching_notice(self, db, item, proof):
        rows = db.execute('''SELECT opportunities.id,opportunities.payload,opportunity_evidence.* FROM opportunity_evidence
            JOIN opportunities ON opportunities.id=opportunity_evidence.opportunity_id
            WHERE (notice_url=? OR notice_sha256=? OR notice_text_sha256=?)
            AND opportunities.id<>? AND opportunities.category<>'alias' ORDER BY opportunities.id''',
                          (proof['notice_url'], proof['notice_sha256'], proof['notice_text_sha256'], item.id)).fetchall()
        rows.sort(key=lambda row: json.loads(row['payload']).get('verification') == 'automatic_evidence')
        for row in rows:
            if self._proof_matches_origin(db, row) and self._same_notice(proof, dict(row)):
                return row
        legacy = db.execute('''SELECT id,payload FROM opportunities WHERE id<>? AND category<>'alias' AND NOT EXISTS
            (SELECT 1 FROM opportunity_evidence WHERE opportunity_id=opportunities.id AND notice_text_sha256 IS NOT NULL)''', (item.id,)).fetchall()
        for row in legacy:
            existing = json.loads(row['payload'])
            if existing.get('observation_id') is None:
                continue
            original = db.execute('''SELECT source_runs.source_id,source_observations.payload FROM source_observations
                JOIN source_runs ON source_runs.id=source_observations.run_id WHERE source_observations.rowid=?''',
                                  (existing['observation_id'],)).fetchone()
            observation = json.loads(original['payload'])
            observation['assessment'] = assess_observation(original['source_id'], observation)
            previous = (self._notice_proof(original['source_id'], observation)
                        if existing['source_url'] == observation['assessment'].get('source_url') else None)
            if previous:
                self._link_opportunity_evidence(db, row['id'], existing['observation_id'], 'primary', previous)
            if previous and self._same_notice(proof, previous):
                return row
        return None

    @staticmethod
    def _same_notice(incoming, previous):
        if canonical_notice_id(incoming['notice_id']) != canonical_notice_id(previous['notice_id']):
            return False
        if incoming['notice_url'] == previous['notice_url']:
            return True
        if incoming['notice_sha256'] == previous['notice_sha256']:
            # Whole-edition hashes are never identities; isolated acts also require the exact issuing institution.
            if 'gazette_act' in (incoming['document_kind'], previous['document_kind']):
                return bool(incoming['institution']) and incoming['institution'] == previous['institution']
            return True
        text_hash = incoming.get('notice_text_sha256')
        return (incoming['document_kind'] == previous['document_kind'] == 'edital' and bool(text_hash)
                and text_hash == previous.get('notice_text_sha256') and bool(incoming['institution'])
                and incoming['institution'] == previous['institution'])

    @staticmethod
    def _link_opportunity_evidence(db, opportunity_id, observation_id, relationship, proof):
        if observation_id is None:
            return
        fields = ('notice_id', 'notice_url', 'notice_sha256', 'institution', 'document_kind', 'notice_text_sha256')
        values = tuple(proof.get(key) if proof else None for key in fields)
        db.execute('''INSERT INTO opportunity_evidence(opportunity_id,observation_id,relationship,notice_id,notice_url,notice_sha256,institution,document_kind,notice_text_sha256)
            VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(opportunity_id,observation_id) DO UPDATE SET
            notice_id=COALESCE(excluded.notice_id,opportunity_evidence.notice_id),
            notice_url=COALESCE(excluded.notice_url,opportunity_evidence.notice_url),
            notice_sha256=COALESCE(excluded.notice_sha256,opportunity_evidence.notice_sha256),
            institution=COALESCE(excluded.institution,opportunity_evidence.institution),
            document_kind=COALESCE(excluded.document_kind,opportunity_evidence.document_kind),
            notice_text_sha256=COALESCE(excluded.notice_text_sha256,opportunity_evidence.notice_text_sha256)''',
                   (opportunity_id, observation_id, relationship, *values))
        from .catalog_projection import invalidate_catalog
        invalidate_catalog(db, opportunity_id)

    @staticmethod
    def _observation_clock(db, observation_id):
        row = db.execute('''SELECT source_runs.checked_at FROM source_observations
            JOIN source_runs ON source_runs.id=source_observations.run_id
            WHERE source_observations.rowid=?''', (observation_id,)).fetchone()
        checked = datetime.fromisoformat(row['checked_at'].replace('Z', '+00:00'))
        return (checked.replace(tzinfo=timezone.utc) if checked.tzinfo is None else checked, observation_id)

    def opportunity_history(self, opportunity_id: str) -> list[dict]:
        """Return the chronological reviewed versions of an opportunity."""
        with self.connection() as db:
            rows = db.execute('SELECT * FROM opportunity_versions WHERE opportunity_id=? ORDER BY id',
                              (opportunity_id,)).fetchall()
            return [{**dict(row), 'payload': json.loads(row['payload'])} for row in rows]

    def catalog(self) -> list[dict]:
        with self.connection() as db:
            rows = db.execute("SELECT id,payload,category FROM opportunities WHERE category IN ('confirmed','unconfirmed') ORDER BY id").fetchall()
            return [self._opportunity_record(db, row) for row in rows]

    @staticmethod
    def _canonical_id(db, opportunity_id):
        visited = set()
        while opportunity_id not in visited:
            visited.add(opportunity_id)
            row = db.execute('SELECT canonical_id FROM opportunity_aliases WHERE alias_id=?', (opportunity_id,)).fetchone()
            if row is None:
                return opportunity_id
            opportunity_id = row['canonical_id']
        raise ValueError('Invalid contest alias cycle')

    def canonical_opportunity_id(self, opportunity_id: str) -> str:
        """Resolve a retained duplicate ID to its public canonical contest without private data."""
        if not isinstance(opportunity_id, str) or not opportunity_id:
            raise ValueError('Invalid contest identifier')
        with self.connection() as db:
            return self._canonical_id(db, opportunity_id)

    def opportunity(self, opportunity_id: str) -> dict | None:
        """Read an existing contest, including records awaiting administrative repair."""
        with self.connection() as db:
            row = db.execute('SELECT id,payload,category FROM opportunities WHERE id=?', (opportunity_id,)).fetchone()
            return self._opportunity_record(db, row) if row else None

    def review_targets(self) -> list[dict]:
        """Return current contest revisions across all categories for authenticated review."""
        with self.connection() as db:
            rows = db.execute("SELECT id,payload,category FROM opportunities WHERE category<>'alias' ORDER BY id").fetchall()
            return [self._opportunity_record(db, row) for row in rows]

    @staticmethod
    def _opportunity_record(db, row):
        latest = db.execute('SELECT MAX(id) AS revision FROM opportunity_versions WHERE opportunity_id=?', (row['id'],)).fetchone()
        return {**json.loads(row['payload']), 'category': row['category'], 'revision': latest['revision'] or 0}

    def saved(self, user_id: int) -> list[str]:
        with self.connection() as db:
            rows = db.execute('SELECT opportunity_id FROM saved WHERE user_id=? ORDER BY opportunity_id', (user_id,)).fetchall()
            return sorted({self._canonical_id(db, row[0]) for row in rows})

    def save(self, user_id: int, opportunity_id: str) -> bool:
        with self.connection() as db:
            opportunity_id = self._canonical_id(db, opportunity_id)
            exists = db.execute("SELECT 1 FROM opportunities WHERE id=? AND category IN ('confirmed','unconfirmed')", (opportunity_id,)).fetchone()
            if not exists:
                return False
            db.execute('INSERT OR IGNORE INTO saved VALUES (?,?)', (user_id, opportunity_id))
            return True

    def followed_publication_urls(self, source_id):
        """Resolve public origin URLs whose subscribers still need ongoing documents."""
        if not isinstance(source_id, str) or not source_id:
            raise ValueError('Invalid followed source')
        with self.connection() as db:
            reference = self._json_field(db, 'opportunities.payload', 'observation_id')
            rows = db.execute(f"""SELECT DISTINCT source_observations.payload FROM source_observations
                JOIN source_runs ON source_runs.id=source_observations.run_id
                JOIN opportunities ON CAST({reference} AS BIGINT)=source_observations.rowid
                JOIN saved ON saved.opportunity_id=opportunities.id WHERE source_runs.source_id=?""", (source_id,))
            return sorted({json.loads(row['payload'])['url'] for row in rows})

    def has_subscribers(self, opportunity_id: str) -> bool:
        """Check whether historical collection still has a subscribed account, including retained aliases."""
        if not isinstance(opportunity_id, str) or not opportunity_id:
            raise ValueError('Invalid subscribed contest identifier')
        with self.connection() as db:
            canonical = self._canonical_id(db, opportunity_id)
            rows = db.execute('SELECT DISTINCT opportunity_id FROM saved').fetchall()
            return any(self._canonical_id(db, row[0]) == canonical for row in rows)

    def unsave(self, user_id: int, opportunity_id: str) -> None:
        with self.connection() as db:
            canonical = self._canonical_id(db, opportunity_id)
            for row in db.execute('SELECT opportunity_id FROM saved WHERE user_id=?', (user_id,)).fetchall():
                if self._canonical_id(db, row['opportunity_id']) == canonical:
                    db.execute('DELETE FROM saved WHERE user_id=? AND opportunity_id=?', (user_id, row['opportunity_id']))

    def add_document(self, user_id: int, document_id: str, title: str, path: str) -> None:
        with self.connection() as db:
            db.execute('INSERT INTO documents(id,user_id,title,path) VALUES (?,?,?,?)',
                       (document_id, user_id, title, path))

    def documents(self, user_id: int) -> list[dict]:
        with self.connection() as db:
            rows = db.execute('SELECT id,title,pages,extraction_status FROM documents WHERE user_id=? ORDER BY rowid', (user_id,)).fetchall()
            return [{**dict(row), 'pages': json.loads(row['pages'])} for row in rows]

    def set_pages(self, user_id: int, document_id: str, pages: list[dict], status: str = 'extracted') -> bool:
        with self.connection() as db:
            cursor = db.execute('UPDATE documents SET pages=?,extraction_status=? WHERE id=? AND user_id=?',
                                (json.dumps(pages, ensure_ascii=False), status, document_id, user_id))
            return cursor.rowcount == 1

    def record_source_run(self, source_id: str, result: dict, expected_checkpoint: dict | None = None,
                          checkpoint_source_id: str | None = None, job_lease: dict | None = None) -> int:
        """Persist observed evidence and advance progress independently of document failures."""
        result = normalize_source_result(compact_authority_evidence(result))
        from .publication_context import recover_publication_context
        observations = [recover_publication_context(self, item) for item in result['observations']]
        if os.environ.get('DENTRO_PROGRESSIVE_EXTRACTION') == '1':
            from .pdf_refresh import refresh_pdf_text
            observations = [item if 'record_type' in item else {**item, 'documents': [refresh_pdf_text(doc, repo=self)
                if doc.get('archive_key') and (not result.get('extraction_archive_key')
                    or doc['archive_key'] == result['extraction_archive_key']) else doc for doc in item.get('documents', [])]} for item in observations]
        with self.connection() as db:
            publisher = db.execute('SELECT revision FROM registry_sources WHERE id=?', (source_id,)).fetchone()
        if publisher is not None:
            observations = [{**item, '_legacy_source_revision': publisher['revision']}
                if any(isinstance(page, dict) and isinstance(page.get('validation'), dict)
                       and page['validation'].get('decision_id') for doc in item.get('documents', [])
                       if isinstance(doc, dict) and isinstance(doc.get('pages'), list)
                       for page in doc['pages']) else item for item in observations]
        result = {**result, 'observations': [item if 'record_type' in item else
            {**item, 'assessment': assess_observation(source_id, item)} for item in observations]}
        run_id = self._persist_source_run(source_id, result, expected_checkpoint, checkpoint_source_id, job_lease)
        self._materialize_source_run(run_id, job_lease)
        return run_id

    def _persist_source_run(self, source_id, result, expected_checkpoint, checkpoint_source_id, job_lease):
        with self.connection() as db:
            # A single writer owns the hash comparison and event insert for this run.
            db.execute('BEGIN IMMEDIATE')
            if job_lease is not None:
                from .job_queue import verify_lease
                verify_lease(db, job_lease)
            reclassification = result.get('collection_mode') == 'reclassification'
            if reclassification:
                if expected_checkpoint is not None:
                    raise ValueError('Reclassification cannot advance collection checkpoints')
                original = result.get('reclassified_observation_id')
                if type(original) is not int or original < 1:
                    raise ValueError('Invalid original observation for reclassification')
                marker = self._json_field(db, 'source_runs.result', 'reclassified_observation_id')
                repaired_version = self._json_field(db, 'source_runs.result', 'target_version')
                target_version = result.get('target_version', 3)
                archive = result.get('extraction_archive_key')
                archive_field = self._json_field(db, 'source_runs.result', 'extraction_archive_key')
                archive_filter = f' AND {archive_field}=?' if archive is not None else ''
                params = (str(original), target_version, archive) if archive is not None else (str(original), target_version)
                quality_version = result.get('extraction_policy_version', 0)
                if type(quality_version) is not int or quality_version < 0:
                    raise ValueError('Invalid extraction policy version')
                quality_field = self._json_field(db, 'source_runs.result', 'extraction_policy_version')
                evidence_revision = result.get('extraction_evidence_revision')
                if evidence_revision is not None and (not isinstance(evidence_revision, str)
                        or len(evidence_revision) != 64):
                    raise ValueError('Invalid extraction evidence revision')
                revision_field = self._json_field(db, 'source_runs.result', 'extraction_evidence_revision')
                revision_filter = f' AND {revision_field}=?' if evidence_revision is not None else ''
                revision_params = (evidence_revision,) if evidence_revision is not None else ()
                previous = db.execute(f'''SELECT id FROM source_runs WHERE {marker}=?
                    AND COALESCE(CAST({repaired_version} AS INTEGER),3)>=?{archive_filter}
                    AND COALESCE(CAST({quality_field} AS INTEGER),0)>=?{revision_filter}''',
                    (*params, quality_version, *revision_params)).fetchone()
                if previous:
                    return previous['id']
            summary = {key: value for key, value in result.items() if key != 'observations'}
            summary['observations_count'] = len(result['observations'])
            summary['outstanding_documents'] = sum(len(item.get('document_errors', [])) + len(item.get('document_deferred', []))
                                                   for item in result['observations'])
            retained = self._new_observations(db, source_id, result['observations'])
            summary['stored_observations_count'] = len(retained)
            summary['deduplicated_observations_count'] = len(result['observations']) - len(retained)
            if source_id == 'history':
                summary['document_retry_urls'] = sorted({entry['url'] for item in result['observations']
                    for entry in item.get('document_errors', []) + item.get('document_deferred', [])})
            cursor = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                                (source_id, result['status'], result['checked_at'], encode_source_record(summary)))
            run_id = cursor.lastrowid
            if os.environ.get('DENTRO_PROGRESSIVE_EXTRACTION') == '1':
                from .job_queue import JobQueue
                queue = JobQueue(self)
                for item in retained:
                    inserted = db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                                          (run_id, encode_source_record(item))).fetchone()
                    if 'record_type' in item:
                        from .ingestion_discovery import retain_record
                        retain_record(db, source_id, item, inserted['id'])
                        continue
                    if os.environ.get('DENTRO_CONTEST_FIRST') == '1':
                        from .contest_workspaces import record_workspace
                        record_workspace(db, source_id, {**item, 'id': inserted['id']})
                    if result.get('metadata_only') and item.get('admission', {}).get('action') != 'exclude':
                        from .linked_resources import register_link
                        from collectors.documents import permitted_url
                        root = item.get('document_url', item['url'])
                        if not item.get('scope_excluded') and permitted_url(source_id, root, context=item):
                            register_link(self, source_id, {**item, 'id': inserted['id']}, item['url'], root,
                                          transaction=db, refresh_after=int(_utc_timestamp(result['checked_at']).timestamp()))
                    if any(doc.get('validation_policy') or doc.get('status') == 'extracted'
                           and doc.get('media_type') != 'application/pdf' for doc in item.get('documents', [])):
                        from .contest_workspaces import workspace_origin
                        scan_kind = ('contest_scan' if os.environ.get('DENTRO_CONTEST_FIRST') == '1'
                                     and workspace_origin(db, source_id, item['url']) else 'document_links_scan')
                        queue.enqueue(scan_kind, f'documentlinkscan:{inserted["id"]}',
                            {'observation_id': inserted['id'], 'source_id': source_id}, priority=30, transaction=db)
            else:
                db.executemany('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                               [(run_id, encode_source_record(item)) for item in retained])
                inserted = db.execute('SELECT source_observations.rowid AS id FROM source_observations WHERE run_id=? ORDER BY source_observations.rowid',
                                      (run_id,)).fetchall()
                for item, observation in zip(retained, inserted, strict=True):
                    if 'record_type' in item:
                        from .ingestion_discovery import retain_record
                        retain_record(db, source_id, item, observation['id'])
            if not reclassification:
                from .ingestion_registry import retain_listing_coverage
                retain_listing_coverage(db, {**result, 'source': source_id})
                self._record_document_versions(db, source_id, result, run_id)
                self._record_document_retries(db, source_id, result, run_id)
                self._advance_source_progress(db, source_id, result, expected_checkpoint, checkpoint_source_id, run_id)
            elif result.get('download_handoff'):
                self._save_document_progress(db, source_id, result['observations'], run_id, result['downloaded_at'])
            if source_id != 'history' and summary.get('sweep_complete') is True:
                pending = db.execute('''SELECT 1 FROM source_linked_offsets WHERE source_id=?
                    AND (next_offset<>0 OR discovery_cursor IS NOT NULL) LIMIT 1''', (source_id,)).fetchone()
                if pending:
                    summary['sweep_complete'] = False
                    db.execute('UPDATE source_runs SET result=? WHERE id=?',
                               (json.dumps(summary, ensure_ascii=False), run_id))
            from .catalog_projection import invalidate_publication
            for observation in retained:
                invalidate_publication(self, db, source_id, observation)
            if not reclassification:
                from .source_inventory import record_inventory
                summary['resource_inventory'] = record_inventory(db, source_id,
                    {**result, 'sweep_complete': summary.get('sweep_complete', False)}, run_id)
                db.execute('UPDATE source_runs SET result=? WHERE id=?',
                           (json.dumps(summary, ensure_ascii=False), run_id))
        return run_id

    def _materialize_source_run(self, run_id, job_lease):
        with self.connection() as db:
            row = db.execute('SELECT source_id,status,checked_at,result FROM source_runs WHERE id=?', (run_id,)).fetchone()
        summary = json.loads(row['result'])
        if summary.get('materialized_at') or row['status'] not in ('success', 'partial'):
            return
        source_id = row['source_id']
        result = {**summary, 'source': source_id, 'status': row['status'], 'checked_at': row['checked_at'],
                  'observations': self.source_observations(run_id)}
        result['observations'] = [item for item in result['observations'] if 'record_type' not in item]
        if result['status'] in ('success', 'partial'):
            from .extraction_jobs import register_documents
            from .publication_sources import discover_publication_institutions
            register_documents(self, result['observations'], job_lease)
            discover_publication_institutions(self, result, job_lease)
            decisions = []
            for observation in result['observations']:
                candidate = automatic_opportunity(source_id, observation)
                if candidate is not None:
                    self.put_reviewed_opportunity(candidate, automatic=True, job_lease=job_lease)
                else:
                    decisions.extend(self._reconsider_automatic_evidence(source_id, observation, job_lease))
            if decisions:
                summary['publication_decisions'] = decisions
            summary['materialized_at'] = datetime.now(timezone.utc).isoformat()
            with self.connection() as db:
                if job_lease is not None:
                    from .job_queue import verify_lease
                    verify_lease(db, job_lease)
                db.execute('UPDATE source_runs SET result=? WHERE id=?',
                           (json.dumps(summary, ensure_ascii=False), run_id))

    def _record_document_versions(self, db, source_id, result, run_id):
        for observation in result['observations']:
            for doc in observation.get('documents', []):
                url, digest = doc['url'], doc['sha256']
                prior = db.execute('''SELECT source_document_versions.sha256,source_runs.checked_at
                    FROM source_document_versions JOIN source_runs ON source_runs.id=source_document_versions.run_id
                    WHERE source_document_versions.source_id=? AND url=?''', (source_id, url)).fetchone()
                if prior and _utc_timestamp(result['checked_at']) < _utc_timestamp(prior['checked_at']):
                    continue
                previous = prior['sha256'] if prior else None
                if previous != digest:
                    db.execute('''INSERT INTO source_document_changes(source_id,run_id,url,change,previous_sha256,sha256)
                        VALUES (?,?,?,?,?,?)''', (source_id, run_id, url, 'changed' if prior else 'new', previous, digest))
                # Even unchanged bytes establish a newer check clock for overlapping manual and background jobs.
                db.execute('''INSERT INTO source_document_versions(source_id,url,sha256,run_id) VALUES (?,?,?,?)
                    ON CONFLICT(source_id,url) DO UPDATE SET sha256=excluded.sha256,run_id=excluded.run_id''',
                           (source_id, url, digest, run_id))

    def _new_observations(self, db, source_id, observations):
        derived = {'assessment', 'documents', 'document_errors', 'document_deferred', 'linked_document_batch',
                   'discovery_cursor', 'discovery_pages_deferred', 'bank_discoveries', 'document_inventory',
                   'exam_availability', 'answer_key_availability', 'retained_pending', 'pending_retry_urls',
                   'text_normalization', 'discovery_fingerprint'}
        retained = []
        fingerprint_field = self._json_field(db, 'source_observations.payload', 'discovery_fingerprint')
        for item in observations:
            metadata = {key: value for key, value in item.items() if key not in derived}
            fingerprint = hashlib.sha256(json.dumps(metadata, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            enriched = any(key in item for key in derived - {'assessment', 'text_normalization'})
            # Listing caches repeat the whole inventory; only fresh evidence or changed metadata needs another ledger row.
            if not enriched and db.execute(f'''SELECT 1 FROM source_observations
                    JOIN source_runs ON source_runs.id=source_observations.run_id
                    WHERE source_runs.source_id=? AND json_extract(source_observations.payload, '$.url')=?
                    AND {fingerprint_field}=? LIMIT 1''', (source_id, item['url'], fingerprint)).fetchone():
                continue
            retained.append({**item, 'discovery_fingerprint': fingerprint})
        return retained

    @staticmethod
    def _json_field(db, column, *path):
        # Identifiers and JSON paths are internal constants; source data remains bound as parameters.
        return (f"({column}::jsonb #>> '{{{','.join(path)}}}')" if hasattr(db, 'raw')
                else f"CAST(json_extract({column}, '$.{'.'.join(path)}') AS TEXT)")

    def _advance_source_progress(self, db, source_id, result, expected, checkpoint_source_id, run_id):
        if expected is None:
            return
        key = source_id if checkpoint_source_id is None else checkpoint_source_id
        if key != source_id and key != 'backfill:' + source_id:
            raise ValueError('Invalid source checkpoint namespace')
        backfill = result.get('collection_mode') == 'backfill'
        batch = result.get('document_batch')
        if not backfill and (result['status'] not in ('success', 'partial') or not (batch or result.get('search_batch'))):
            return
        current = db.execute('SELECT next_offset,generation,search_cursor FROM source_offsets WHERE source_id=?', (key,)).fetchone()
        checkpoint = self._checkpoint(current)
        if expected != checkpoint:
            return
        offset = batch.get('next_offset') if batch and result['status'] != 'failed' else checkpoint['offset'] if backfill else 0
        cursor = result['backfill_state'] if backfill else result.get('search_batch', {}).get('next_cursor', checkpoint['search_cursor'])
        if type(offset) is not int or offset < 0:
            raise ValueError('Invalid next document offset')
        db.execute('''INSERT INTO source_offsets(source_id,next_offset,generation,search_cursor) VALUES (?,?,?,?)
            ON CONFLICT(source_id) DO UPDATE SET next_offset=excluded.next_offset,generation=excluded.generation,search_cursor=excluded.search_cursor''',
                   (key, offset, checkpoint['generation'] + 1,
                    json.dumps(cursor, ensure_ascii=False) if cursor is not None else None))
        if result['status'] in ('success', 'partial'):
            self._save_document_progress(db, source_id, result['observations'], run_id, result['checked_at'])

    def _save_document_progress(self, db, source_id, observations, run_id, checked_at):
        for item in observations:
            linked = item.get('linked_document_batch')
            if linked is None and 'discovery_cursor' not in item:
                continue
            previous = db.execute('''SELECT next_offset,discovery_cursor,source_runs.checked_at FROM source_linked_offsets
                LEFT JOIN source_runs ON source_runs.id=source_linked_offsets.updated_run_id
                WHERE source_linked_offsets.source_id=? AND parent_url=?''', (source_id, item['url'])).fetchone()
            if previous and previous['checked_at'] is not None and _utc_timestamp(checked_at) < _utc_timestamp(previous['checked_at']):
                continue
            offset = linked['next_offset'] if linked is not None else previous['next_offset'] if previous else 0
            if type(offset) is not int or offset < 0:
                raise ValueError('Invalid next linked document offset')
            cursor = previous['discovery_cursor'] if previous else None
            if 'discovery_cursor' in item:
                cursor = json.dumps(item['discovery_cursor'], ensure_ascii=False) if item['discovery_cursor'] is not None else None
            db.execute('''INSERT INTO source_linked_offsets(source_id,parent_url,next_offset,discovery_cursor,updated_run_id) VALUES (?,?,?,?,?)
                ON CONFLICT(source_id,parent_url) DO UPDATE SET next_offset=excluded.next_offset,
                discovery_cursor=excluded.discovery_cursor,updated_run_id=excluded.updated_run_id''',
                       (source_id, item['url'], offset, cursor, run_id))

    def _reconsider_automatic_evidence(self, source_id, observation, job_lease=None):
        with self.connection() as db:
            previous = db.execute('SELECT payload FROM opportunities WHERE id=?', (automatic_id(source_id, observation),)).fetchone()
            targets = [(json.loads(previous['payload']), None)] if previous else []
            linked = db.execute('''SELECT opportunities.payload,opportunity_evidence.notice_url,source_observations.payload AS observation_payload
                FROM opportunity_evidence JOIN opportunities ON opportunities.id=opportunity_evidence.opportunity_id
                JOIN source_observations ON source_observations.rowid=opportunity_evidence.observation_id
                JOIN source_runs ON source_runs.id=source_observations.run_id
                WHERE source_runs.source_id=? AND json_extract(source_observations.payload, '$.url')=?
                AND opportunity_evidence.notice_url IS NOT NULL ORDER BY source_observations.rowid DESC''', (source_id, observation['url']))
            seen = {payload['id'] for payload, _ in targets}
            for row in linked:
                payload = json.loads(row['payload'])
                if payload['id'] not in seen:
                    targets.append((payload, {'observation': json.loads(row['observation_payload']),
                                              'notice_url': row['notice_url']}))
                    seen.add(payload['id'])
        decisions = []
        for payload, associated in targets:
            decision = self._reconsider_notice(payload, observation, associated, job_lease)
            if decision is not None:
                decisions.append({'opportunity_id': payload['id'], 'observation_id': observation['id'],
                                  'outcome': decision[0], 'reason': decision[1]})
        return decisions

    def _reconsider_notice(self, payload, observation, associated, job_lease=None):
        if payload.get('verification') != 'automatic_evidence':
            return
        prior_observation = associated['observation'] if associated is not None else self.observation(payload['observation_id'])
        source_url = associated['notice_url'] if associated is not None else payload['source_url']
        observed = next((doc for doc in observation.get('documents', [])
                         if doc['url'] == source_url or doc.get('act_url') == source_url), None)
        if observed is None:
            return 'preserved', 'Previously verified document is absent from this collection batch.'
        assessment = observation['assessment']
        if observed.get('status') != 'extracted':
            return 'preserved', 'Current document has not been completely extracted.'
        if assessment.get('source_url') not in (observed['url'], observed.get('act_url')):
            return 'preserved', 'Assessment evaluates a different document from the verified publication.'
        if set(assessment['missing']) & {'jurisdiction', 'official_document', 'full_official_document',
                                        'act_boundary', 'single_contest_document'}:
            return 'preserved', 'Publisher context or document boundaries are insufficient for withdrawal.'
        prior_document = next((doc for doc in prior_observation.get('documents', [])
                               if doc['url'] == source_url or doc.get('act_url') == source_url), None) if prior_observation else None
        old_hash = prior_document.get('act_sha256', prior_document['sha256']) if prior_document else None
        new_hash = observed.get('act_sha256', observed['sha256'])
        if prior_document is not None and old_hash == new_hash:
            previous_version = prior_observation.get('assessment', {}).get('version')
            if previous_version == observation['assessment']['version'] or observed.get('status') != 'extracted':
                return
        # Corrected rules can invalidate an old interpretation after a fresh extraction of unchanged bytes.
        changed = self.put_reviewed_opportunity(replace(Opportunity(**payload), observation_id=observation['id'],
                                                requires_review=True, evidence=observation['assessment']['evidence']),
                                               automatic=True, job_lease=job_lease)
        if changed:
            return 'review', 'Complete official evidence no longer satisfies publication requirements: ' + ', '.join(assessment['missing'])
        return 'preserved', 'A newer or administratively reviewed decision prevented automatic withdrawal.'

    def _record_document_retries(self, db, source_id, result, run_id):
        for item in result['observations']:
            for document in item.get('documents', []):
                if document.get('status') != 'extraction_failed':
                    db.execute('DELETE FROM source_document_retries WHERE source_id=? AND url=? AND last_failed_at<=?',
                               (source_id, document['url'], _utc_timestamp(result['checked_at']).isoformat()))
            errors = item.get('document_errors', []) + [
                {'url': doc['url'], 'error': doc.get('error', 'extraction_failed')}
                for doc in item.get('documents', []) if doc.get('status') == 'extraction_failed']
            if not errors:
                continue
            checked_at = _utc_timestamp(result['checked_at'])
            for failure in {entry['url']: entry for entry in errors}.values():
                previous = db.execute('SELECT attempts,last_failed_at FROM source_document_retries WHERE source_id=? AND url=?',
                                      (source_id, failure['url'])).fetchone()
                document = db.execute('''SELECT source_runs.checked_at FROM source_document_versions
                    JOIN source_runs ON source_runs.id=source_document_versions.run_id
                    WHERE source_document_versions.source_id=? AND url=?''', (source_id, failure['url'])).fetchone()
                if previous and checked_at < _utc_timestamp(previous['last_failed_at']) or document and checked_at < _utc_timestamp(document['checked_at']):
                    continue
                attempts = previous['attempts'] + 1 if previous else 1
                delay = min(900 * 2 ** min(attempts - 1, 10), 604800)
                next_retry = (checked_at + timedelta(seconds=delay)).isoformat()
                db.execute('''INSERT INTO source_document_retries(source_id,url,attempts,next_retry_at,last_failed_at,last_error,run_id)
                    VALUES (?,?,?,?,?,?,?) ON CONFLICT(source_id,url) DO UPDATE SET
                    attempts=excluded.attempts,next_retry_at=excluded.next_retry_at,last_failed_at=excluded.last_failed_at,
                    last_error=excluded.last_error,run_id=excluded.run_id''',
                           (source_id, failure['url'], attempts, next_retry, checked_at.isoformat(),
                            failure.get('error', 'document_failed'), run_id))

    def document_retry_after(self, source_id: str, now: datetime | None = None) -> dict:
        """Return outstanding future document backoffs without hiding their recorded failures."""
        now = datetime.now(timezone.utc) if now is None else now
        if not isinstance(source_id, str) or not isinstance(now, datetime) or now.tzinfo is None:
            raise ValueError('Invalid document retry lookup')
        with self.connection() as db:
            rows = db.execute('SELECT url,next_retry_at FROM source_document_retries WHERE source_id=?',
                              (source_id,)).fetchall()
            return {row['url']: row['next_retry_at'] for row in rows
                    if datetime.fromisoformat(row['next_retry_at']) > now
                    and not outside_catalog_window(source_id, row['url'])}

    def linked_document_offsets(self, source_id: str, since: str | None = None) -> dict:
        """Include active work and only those completed children visited in this collection epoch."""
        if not isinstance(source_id, str) or since is not None and not isinstance(since, str):
            raise ValueError('Invalid linked document epoch')
        if since is not None:
            since = datetime.fromisoformat(since.replace('Z', '+00:00')).isoformat()
        with self.connection() as db:
            rows = db.execute('''SELECT parent_url,next_offset FROM source_linked_offsets
                LEFT JOIN source_runs ON source_runs.id=source_linked_offsets.updated_run_id
                WHERE source_linked_offsets.source_id=? AND (CAST(? AS TEXT) IS NULL OR next_offset<>0 OR discovery_cursor IS NOT NULL
                    OR source_runs.checked_at>=?)''', (source_id, since, since)).fetchall()
            return {row['parent_url']: row['next_offset'] for row in rows
                    if not outside_catalog_window(source_id, row['parent_url'])}

    def discovery_cursors(self, source_id: str) -> dict:
        """Resume bounded official and banca page traversal after process restarts."""
        with self.connection() as db:
            rows = db.execute('SELECT parent_url,discovery_cursor FROM source_linked_offsets WHERE source_id=? AND discovery_cursor IS NOT NULL',
                              (source_id,)).fetchall()
            return {row['parent_url']: json.loads(row['discovery_cursor']) for row in rows
                    if not outside_catalog_window(source_id, row['parent_url'])}

    def pending_observations(self, source_id: str) -> list[dict]:
        """Recover original parent metadata so vanished listing entries can finish queued work."""
        derived = {'documents', 'document_errors', 'document_deferred', 'assessment',
                   'linked_document_batch', 'discovery_cursor', 'discovery_pages_deferred', 'bank_discoveries',
                   'document_retry_after', 'exam_availability', 'answer_key_availability', 'retained_pending', 'pending_retry_urls',
                   'act_text', 'discovery_fingerprint'}
        with self.connection() as db:
            parents = {row['parent_url'] for row in db.execute('''SELECT parent_url FROM source_linked_offsets WHERE source_id=?
                AND (next_offset<>0 OR discovery_cursor IS NOT NULL)''', (source_id,))}
            retry_parents = self._retry_parent_urls(db, source_id)
            parents.update(retry_parents)
            pending = []
            for parent_url in sorted(parents):
                rows = db.execute('''SELECT source_observations.payload FROM source_observations
                    JOIN source_runs ON source_runs.id=source_observations.run_id
                    WHERE source_runs.source_id=? AND json_extract(source_observations.payload, '$.url')=?
                    ORDER BY source_observations.rowid DESC''', (source_id, parent_url))
                latest, inventory = None, None
                for row in rows:
                    payload = json.loads(row['payload'])
                    if latest is None:
                        latest = payload
                    if payload.get('document_inventory'):
                        inventory = payload['document_inventory']
                        break
                if latest is not None:
                    label = latest.get('title')
                    if source_id != 'history' and (latest.get('scope_excluded') == 'before_catalog_window'
                            or outside_catalog_window(source_id, parent_url, label if isinstance(label, str) else '')):
                        continue
                    item = {key: value for key, value in latest.items() if key not in derived}
                    if inventory is not None:
                        item['document_inventory'] = inventory
                    item['pending_retry_urls'] = sorted(retry_parents.get(parent_url, set()))
                    # Old search snippets locate work; only freshly fetched pages establish new facts.
                    item['excerpt'] = ''
                    pending.append(item)
            return pending

    @staticmethod
    def _retry_parent_urls(db, source_id):
        retries = db.execute('SELECT url,run_id FROM source_document_retries WHERE source_id=?', (source_id,)).fetchall()
        by_run = {}
        for retry in retries:
            by_run.setdefault(retry['run_id'], set()).add(retry['url'])
        parents = {}
        for run_id, urls in by_run.items():
            for row in db.execute('SELECT payload FROM source_observations WHERE run_id=?', (run_id,)):
                observation = json.loads(row['payload'])
                failures = observation.get('document_errors', []) + observation.get('document_deferred', [])
                failures += [doc for doc in observation.get('documents', []) if doc.get('status') == 'extraction_failed']
                failed_urls = {item['url'] for item in failures if item['url'] in urls}
                if failed_urls:
                    parents.setdefault(observation['url'], set()).update(failed_urls)
        return parents

    @staticmethod
    def _checkpoint(row):
        return {'offset': row['next_offset'], 'generation': row['generation'],
                'search_cursor': json.loads(row['search_cursor']) if row['search_cursor'] is not None else None} if row else {
                    'offset': 0, 'generation': 0, 'search_cursor': None}

    def source_checkpoint(self, source_id: str) -> dict:
        # Generation distinguishes the same offset in different cycles.
        with self.connection() as db:
            row = db.execute('SELECT next_offset,generation,search_cursor FROM source_offsets WHERE source_id=?', (source_id,)).fetchone()
            return self._checkpoint(row)

    def source_runs(self) -> list[dict]:
        with self.connection() as db:
            rows = db.execute('SELECT id,source_id,result FROM source_runs ORDER BY id DESC LIMIT 100').fetchall()
            return [{'id': row['id'], 'source_id': row['source_id'], **json.loads(row['result'])} for row in rows]

    def source_run(self, run_id: int) -> dict | None:
        """Read the persisted, normalized run summary without extracted document bodies."""
        if type(run_id) is not int or run_id < 1:
            raise ValueError('Invalid source run identifier')
        with self.connection() as db:
            row = db.execute('SELECT id,source_id,result FROM source_runs WHERE id=?', (run_id,)).fetchone()
            return {'id': row['id'], 'source_id': row['source_id'], **json.loads(row['result'])} if row else None

    def history_sweeps(self) -> list[dict]:
        """Read the latest requested historical collection separately for every focused contest."""
        with self.connection() as db:
            rows = db.execute('''SELECT id,result FROM source_runs WHERE source_id='history'
                AND id IN (SELECT MAX(id) FROM source_runs WHERE source_id='history'
                    GROUP BY json_extract(source_runs.result, '$.focus_opportunity_id')) ORDER BY id''').fetchall()
            retries = db.execute("SELECT url,next_retry_at FROM source_document_retries WHERE source_id='history'").fetchall()
            sweeps = []
            for row in rows:
                result = json.loads(row['result'])
                if not result.get('focus_opportunity_id'):
                    continue
                urls = set(result.get('document_retry_urls', []))
                sweeps.append({'id': row['id'], **result,
                               'document_retries': [dict(retry) for retry in retries if retry['url'] in urls]})
            return sweeps

    def source_changes(self) -> list[dict]:
        """Return recent observed document versions for administrative review."""
        with self.connection() as db:
            rows = db.execute("""SELECT source_document_changes.*,source_runs.checked_at
                FROM source_document_changes JOIN source_runs ON source_runs.id=source_document_changes.run_id
                ORDER BY source_document_changes.id DESC LIMIT 500""").fetchall()
            return [dict(row) for row in rows]

    def source_status(self) -> list[dict]:
        """Return each source's latest attempt and latest successful contact."""
        with self.connection() as db:
            mode = self._json_field(db, 'source_runs.result', 'collection_mode')
            daily = f"COALESCE({mode}, 'daily') NOT IN ('backfill','reclassification','gazette_index')"
            rows = db.execute(f"""WITH attempts AS (
                    SELECT id,ROW_NUMBER() OVER (PARTITION BY source_id ORDER BY checked_at DESC,id DESC) AS rank
                    FROM source_runs WHERE {daily}), successes AS (
                    SELECT id,ROW_NUMBER() OVER (PARTITION BY source_id ORDER BY checked_at DESC,id DESC) AS rank
                    FROM source_runs WHERE status IN ('success','partial') AND {daily})
                SELECT id,source_id,status,result FROM source_runs WHERE id IN
                    (SELECT id FROM attempts WHERE rank=1 UNION SELECT id FROM successes WHERE rank=1)
                ORDER BY checked_at DESC,id DESC""").fetchall()
            sources = {}
            for row in rows:
                item = {'id': row['id'], **json.loads(row['result'])}
                status = sources.setdefault(row['source_id'], {
                    'source_id': row['source_id'], 'last_attempt': None, 'last_success': None})
                if status['last_attempt'] is None:
                    status['last_attempt'] = item
                if status['last_success'] is None and row['status'] in ('success', 'partial'):
                    status['last_success'] = item
            retries = db.execute('SELECT source_id,url,attempts,next_retry_at,last_error FROM source_document_retries')
            for retry in retries:
                if retry['source_id'] in sources and not outside_catalog_window(retry['source_id'], retry['url']):
                    sources[retry['source_id']].setdefault('document_retries', []).append(dict(retry))
            return sorted(sources.values(), key=lambda item: item['source_id'])

    def backfill_progress(self) -> dict:
        """Read durable bootstrap windows independently of daily source checkpoints."""
        with self.connection() as db:
            rows = db.execute('SELECT source_id,search_cursor FROM source_offsets WHERE source_id LIKE ?', ('backfill:%',))
            return {row['source_id'].removeprefix('backfill:'): json.loads(row['search_cursor'])
                    for row in rows if row['search_cursor'] is not None}

    def collection_coverage(self) -> dict:
        """Count distinct collected publications, documents, and proven contest identities."""
        with self.connection() as db:
            db.execute('BEGIN')
            sources = {row['source_id']: {'publications': set(), 'acts': set(), 'documents': set(),
                       'extracted': set(), 'leads': set(), 'pending': set()}
                       for row in db.execute('SELECT DISTINCT source_id FROM source_runs')}
            rows = self._coverage_publications(db)
            contests, leads, reasons, latest_reasons = set(), set(), {}, {}
            for row in rows:
                source = sources.setdefault(row['source_id'], {'publications': set(), 'acts': set(), 'documents': set(),
                    'extracted': set(), 'leads': set(), 'pending': set()})
                source['publications'].add(row['url'])
                if row['act_url'] and (row['act_isolated'] in ('1', 'true') or row['origin_isolated'] in ('1', 'true')):
                    source['acts'].add(row['act_url'])
                if row['contest_key']:
                    contests.add(row['contest_key'])
                missing = json.loads(row['missing']) if row['missing'] is not None else []
                if row['role_status'] == 'confirmed_it' and row['category'] != 'excluded' and 'role_context' not in missing:
                    source['leads'].add(row['url'])
                    leads.add((row['source_id'], row['url']))
                if row['missing'] is not None:
                    latest_reasons[(row['source_id'], row['url'])] = missing
            for missing in latest_reasons.values():
                for reason in missing:
                    reasons[reason] = reasons.get(reason, 0) + 1
            self._coverage_documents(db, sources)
            for row in db.execute('SELECT source_id,parent_url FROM source_linked_offsets WHERE next_offset<>0 OR discovery_cursor IS NOT NULL'):
                sources.setdefault(row['source_id'], {'publications': set(), 'acts': set(), 'documents': set(),
                    'extracted': set(), 'leads': set(), 'pending': set()})['pending'].add(row['parent_url'])
            for source_id in sources:
                sources[source_id]['pending'].update(self._retry_parent_urls(db, source_id))
            published, pending_review = 0, 0
            for row in db.execute("SELECT id,payload,category FROM opportunities WHERE category<>'alias'"):
                payload = json.loads(row['payload'])
                details = payload.get('details')
                contests.add(details.get('contest_key', row['id']) if details else row['id'])
                published += row['category'] in ('confirmed', 'unconfirmed')
                pending_review += row['category'] == 'review'
        backfill = self.backfill_progress()
        status = {item['source_id']: item for item in self.source_status()}
        details = [{'source_id': source_id, 'unique_publications': len(data['publications']),
                    'isolated_acts': len(data['acts']), 'unique_documents': len(data['documents']),
                    'extracted_documents': len(data['extracted']), 'confirmed_it_leads': len(data['leads']),
                    'pending_parents': len(data['pending']), 'backfill': backfill.get(source_id),
                    'last_checked_at': status.get(source_id, {}).get('last_attempt', {}).get('checked_at'),
                    'document_statuses': data.get('document_statuses', {}),
                    'search_window': {key: value for key, value in status.get(source_id, {}).get('last_attempt', {}).get('search_batch', {}).items()
                                      if key in ('start_date', 'end_date', 'listing_complete', 'pages_processed', 'failure')},
                    'pending_downloads': len(status.get(source_id, {}).get('document_retries', []))}
                   for source_id, data in sorted(sources.items())]
        return {'unique_publications': sum(item['unique_publications'] for item in details),
                'isolated_acts': sum(item['isolated_acts'] for item in details),
                'unique_documents': len(set().union(*(data['documents'] for data in sources.values()))),
                'extracted_documents': len(set().union(*(data['extracted'] for data in sources.values()))),
                'identified_contests': len(contests - {None}), 'confirmed_it_leads': len(leads),
                'published_contests': published, 'pending_review_contests': pending_review,
                'review_reasons': reasons, 'sources': details,
                'publication_unit': 'distinct source and canonical publication URL',
                'contest_unit': 'explicit contest key or persisted contest record; publications may contain multiple contests'}

    def _coverage_publications(self, db):
        if hasattr(db, 'raw'):
            # FunctionScan evaluates the large payload once per observation instead
            # of reparsing its entire PDF text for every projected metadata field.
            return db.execute('''SELECT source_runs.source_id,publication.url,publication.contest_key,
                publication.assessment #>> '{fields,role_status}' AS role_status,
                publication.assessment->>'missing' AS missing,publication.assessment->>'category' AS category,
                publication.diary_origin->>'act_url' AS act_url,publication.act_isolated,
                publication.diary_origin->>'act_isolated' AS origin_isolated
                FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
                CROSS JOIN LATERAL jsonb_to_record(source_observations.payload::jsonb) AS publication(
                    url TEXT,contest_key TEXT,assessment JSONB,diary_origin JSONB,act_isolated TEXT)
                ORDER BY source_runs.checked_at,source_observations.id''')
        fields = {key: self._json_field(db, 'source_observations.payload', *path) for key, path in {
            'url': ('url',), 'contest_key': ('contest_key',), 'role_status': ('assessment', 'fields', 'role_status'),
            'missing': ('assessment', 'missing'), 'category': ('assessment', 'category'), 'act_url': ('diary_origin', 'act_url'),
            'act_isolated': ('act_isolated',), 'origin_isolated': ('diary_origin', 'act_isolated')}.items()}
        return db.execute('SELECT source_runs.source_id,' + ','.join(
            f'{expression} AS {key}' for key, expression in fields.items()) + ''' FROM source_observations
            JOIN source_runs ON source_runs.id=source_observations.run_id
            ORDER BY source_runs.checked_at,source_observations.rowid''')

    def _coverage_documents(self, db, sources):
        mode = self._json_field(db, 'source_runs.result', 'collection_mode')
        if hasattr(db, 'raw'):
            query = f"""SELECT source_runs.source_id,doc->>'url' AS url,doc->>'status' AS status,
                source_observations.id AS observation_id FROM source_observations
                JOIN source_runs ON source_runs.id=source_observations.run_id
                CROSS JOIN LATERAL jsonb_array_elements(COALESCE(source_observations.payload::jsonb->'documents','[]')) AS doc
                WHERE COALESCE({mode},'daily')<>'reclassification' ORDER BY source_runs.checked_at,source_observations.id"""
        else:
            query = f"""SELECT source_runs.source_id,json_extract(doc.value,'$.url') AS url,
                json_extract(doc.value,'$.status') AS status,source_observations.rowid AS observation_id
                FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
                JOIN json_each(source_observations.payload,'$.documents') AS doc
                WHERE COALESCE({mode},'daily')<>'reclassification' ORDER BY source_runs.checked_at,source_observations.rowid"""
        latest = {}
        for row in db.execute(query):
            source = sources[row['source_id']]
            source['documents'].add(row['url'])
            latest[(row['source_id'], row['url'])] = row['status']
            if row['status'] == 'extracted':
                source['extracted'].add(row['url'])
            else:
                source['extracted'].discard(row['url'])
        for (source_id, _), extraction_status in latest.items():
            counts = sources[source_id].setdefault('document_statuses', {})
            counts[extraction_status] = counts.get(extraction_status, 0) + 1

    def source_observations(self, run_id: int | None = None) -> list[dict]:
        with self.connection() as db:
            rows = db.execute('''SELECT source_observations.rowid AS id,run_id,payload,source_runs.source_id
                FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
                WHERE (? IS NULL OR run_id=?) ORDER BY source_observations.rowid DESC LIMIT 5000''',
                (run_id, run_id)).fetchall()
            seen, observations = set(), []
            for row in rows:
                payload = json.loads(row['payload'])
                fingerprint = (row['source_id'], json.dumps(payload, sort_keys=True, ensure_ascii=False))
                if run_id is None and fingerprint in seen:
                    continue
                seen.add(fingerprint)
                observations.append({'id': row['id'], 'run_id': row['run_id'], **payload})
                if len(observations) == 500:
                    break
            return observations

    def document_path(self, user_id: int, document_id: str) -> str | None:
        with self.connection() as db:
            row = db.execute('SELECT path FROM documents WHERE id=? AND user_id=?',
                             (document_id, user_id)).fetchone()
            return row['path'] if row else None

    def delete_document(self, user_id: int, document_id: str) -> None:
        with self.connection() as db:
            db.execute('DELETE FROM documents WHERE id=? AND user_id=?', (document_id, user_id))

    def observation(self, observation_id: int) -> dict | None:
        with self.connection() as db:
            row = db.execute('SELECT rowid AS id,run_id,payload FROM source_observations WHERE rowid=?',
                             (observation_id,)).fetchone()
            return {'id': row['id'], 'run_id': row['run_id'], **json.loads(row['payload'])} if row else None

    def opportunity_observations(self, opportunity_id: str) -> list[dict]:
        """Return collected document history for canonical pages attached to a contest."""
        with self.connection() as db:
            opportunity_id = self._canonical_id(db, opportunity_id)
            item = db.execute('SELECT payload FROM opportunities WHERE id=?', (opportunity_id,)).fetchone()
            if item is None:
                return []
            payloads = [json.loads(item['payload'])] + [json.loads(row['payload']) for row in db.execute(
                'SELECT payload FROM opportunity_versions WHERE opportunity_id=?', (opportunity_id,))]
            origins = set()
            for payload in payloads:
                observation = db.execute('''SELECT source_runs.source_id,source_observations.payload
                    FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
                    WHERE source_observations.rowid=?''', (payload.get('observation_id'),)).fetchone()
                if observation:
                    origins.add(observation_identity(observation['source_id'], json.loads(observation['payload'])))
            observations = {}
            linked = db.execute('''SELECT source_observations.rowid AS id,run_id,payload,source_runs.checked_at,source_runs.source_id
                FROM opportunity_evidence JOIN source_observations ON source_observations.rowid=opportunity_evidence.observation_id
                JOIN source_runs ON source_runs.id=source_observations.run_id
                WHERE opportunity_evidence.opportunity_id=? ORDER BY source_observations.rowid DESC LIMIT 500''',
                                (opportunity_id,))
            for row in linked:
                body = json.loads(row['payload'])
                observations[row['id']] = {'id': row['id'], 'run_id': row['run_id'], 'checked_at': row['checked_at'], **body}
                origins.add(observation_identity(row['source_id'], body))
            for identity in origins:
                source, url = identity[:2]
                rows = db.execute('''SELECT source_observations.rowid AS id,run_id,payload,source_runs.checked_at
                    FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
                    WHERE source_runs.source_id=? AND json_extract(source_observations.payload, '$.url')=?
                    ORDER BY source_observations.rowid DESC LIMIT 500''', (source, url))
                for row in rows:
                    body = json.loads(row['payload'])
                    if observation_identity(source, body) != identity:
                        continue
                    observations[row['id']] = {'id': row['id'], 'run_id': row['run_id'],
                                              'checked_at': row['checked_at'], **body}
            history_ids = [opportunity_id] + [row['alias_id'] for row in db.execute(
                'SELECT alias_id FROM opportunity_aliases WHERE canonical_id=?', (opportunity_id,))]
            rows = db.execute('''SELECT source_observations.rowid AS id,run_id,payload,source_runs.checked_at
                FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
                WHERE json_extract(source_observations.payload, '$.focus_opportunity_id') IN (''' + ','.join('?' for _ in history_ids) + ''')
                ORDER BY source_observations.rowid DESC LIMIT 500''', tuple(history_ids))
            for row in rows:
                observations[row['id']] = {'id': row['id'], 'run_id': row['run_id'],
                                          'checked_at': row['checked_at'], **json.loads(row['payload'])}
            return sorted(observations.values(), key=lambda observation: (
                observation['checked_at'].replace('Z', '+00:00'), observation['id']))[-500:]

    def public_records(self, opportunity_id: str | None = None) -> list[dict]:
        """Read approved fields and attach identity-matched official lifecycle evidence."""
        fields = ('id', 'title', 'institution', 'jurisdiction', 'status', 'role_status',
                  'workplace', 'regime', 'selection_kind', 'source_url')
        with self.connection() as db:
            db.execute('BEGIN')
            query = "SELECT payload,category FROM opportunities WHERE category IN ('confirmed','unconfirmed')"
            rows = db.execute(query + (' AND id=?' if opportunity_id is not None else '') + ' ORDER BY id',
                              (opportunity_id,) if opportunity_id is not None else ()).fetchall()
            items = []
            for row in rows:
                item = json.loads(row['payload'])
                from .legacy_publication_validation import opportunity_current
                if not opportunity_current(db, item['id'], expected=item):
                    continue
                public = {key: item[key] for key in fields}
                public['category'] = row['category']
                public['registration_deadline'] = item.get('registration_deadline')
                public['verification'] = item.get('verification', 'reviewed')
                public['evidence'] = item.get('evidence')
                public['details'] = item.get('details')
                public['lifecycle'] = item.get('lifecycle')
                public['search_aliases'] = institution_aliases(item['institution'])
                evidence = db.execute('''SELECT source_observations.payload,source_runs.checked_at
                    FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
                    WHERE source_observations.rowid=?''', (item.get('observation_id'),)).fetchone()
                public['source_checked_at'] = evidence['checked_at'] if evidence else None
                payload = json.loads(evidence['payload']) if evidence else {}
                public['source_published_at'] = payload.get('published_at')
                public['source_location'] = {key: payload[key] for key in ('page', 'sheet', 'row', 'workbook_url') if payload.get(key) is not None}
                versions = db.execute('SELECT id,payload,recorded_at FROM opportunity_versions WHERE opportunity_id=? ORDER BY id',
                                      (item['id'],)).fetchall()
                public['revision'] = versions[-1]['id'] if versions else 0
                public['history'] = []
                public['field_sources'] = {'registration_deadline': None}
                last_deadline = None
                stable = self._stable_notice_proof(db, item['id'])
                for version in versions:
                    prior = json.loads(version['payload'])
                    if not self._version_matches_notice(db, prior, stable):
                        continue
                    deadline = prior.get('registration_deadline')
                    if deadline != last_deadline:
                        public['field_sources']['registration_deadline'] = (
                            {'source_url': prior.get('source_url'), 'recorded_at': version['recorded_at']}
                            if deadline else None)
                        last_deadline = deadline
                    public['history'].append({**{key: prior.get(key) for key in ('title', 'status', 'registration_deadline', 'source_url')},
                                              'recorded_at': version['recorded_at']})
                items.append(public)
        for item in items:
            if isinstance(item.get('details'), dict) and item['details'].get('ingestion_version') == 2:
                from .ingestion_publication import projected_age
                from .lifecycle import refresh_lifecycle
                item['lifecycle'] = refresh_lifecycle(item)
                item['catalog_age'] = projected_age(item)
                continue
            observations = self.opportunity_observations(item['id'])
            item['lifecycle'] = public_lifecycle(item, observations)
            item['catalog_age'] = contest_age(item, observations)
        return items

    @staticmethod
    def _version_matches_notice(db, payload, stable):
        if stable is None or stable.get('ambiguous') or payload.get('observation_id') is None:
            return True
        row = db.execute('SELECT payload FROM source_observations WHERE rowid=?', (payload['observation_id'],)).fetchone()
        if row is None:
            return True
        document = next((doc for doc in json.loads(row['payload']).get('documents', [])
                         if doc['url'] == payload['source_url'] and doc.get('status') == 'extracted'), None)
        actual = canonical_notice_id(notice_identifier(document)) if document is not None else None
        return actual is None or actual == canonical_notice_id(stable['notice_id'])
