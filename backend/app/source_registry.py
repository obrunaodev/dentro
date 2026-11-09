"""Maintain the operational publication registry independently of seed files and deployments."""
import copy
import hashlib
import json
import time
from contextlib import nullcontext
from datetime import datetime, timezone

from collectors.registry import validate_source
from collectors.banks import public_url
from .job_queue import verify_lease
from .ingestion_registry import reader_status, synchronize_channel, validate_reader_result


class RegistryNotInitialized(RuntimeError):
    """Report missing bootstrap data without silently reverting to bundled JSON."""


def validate_entry(value):
    """Validate external discovery records before storing or scheduling their URLs."""
    if not isinstance(value, dict) or not isinstance(value.get('id'), str) or not 1 <= len(value['id']) <= 100:
        raise ValueError('Invalid registry identity')
    if not {'url', 'label', 'provenance_url', 'kind', 'geography', 'jurisdiction', 'branch'} <= value.keys():
        raise ValueError('Incomplete registry source')
    if value.get('authority_status', 'seeded') not in ('pending', 'seeded', 'approved', 'rejected'):
        raise ValueError('Invalid publisher authority status')
    if not isinstance(value.get('url'), str) or not isinstance(value.get('label'), str) or not value['label'].strip():
        raise ValueError('Invalid registry publisher')
    https = 'https://' + value['url'][7:] if value['url'].startswith('http://') else value['url']
    if not public_url(https) or not isinstance(value.get('provenance_url'), str) or not public_url(value['provenance_url']):
        raise ValueError('Registry publisher requires public provenance')
    definition = value.get('definition')
    probe = definition if definition is not None else {
        # A discovered URL is not yet an approved adapter; validate its metadata independently.
        'label': value['label'], 'url': value['provenance_url'], 'adapter': 'html', 'role': value['kind'],
        'jurisdiction': value['jurisdiction'], 'branch': value['branch'], 'geography': value['geography'], 'config': {}}
    canonical = validate_source(probe)
    if definition is not None and any(canonical[key] != value[key] for key in ('jurisdiction', 'branch', 'geography')):
        raise ValueError('Source mapping must match its registry geography and branch')
    return copy.deepcopy(value)


def _lock_registry_dependents(db, repo, registry_id):
    # A merge locks workspaces before projection requests; lock affected
    # workspaces first to avoid reversing that order on the upsert.
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    db.execute('''SELECT id FROM contest_workspaces WHERE id IN (
        SELECT workspace_id FROM ingestion_employer_dependencies WHERE registry_id=?
        UNION SELECT link.workspace_id FROM workspace_record_links link
        JOIN ingestion_channel_aliases alias ON alias.source_id=link.source_id
        JOIN ingestion_channels channel ON channel.id=alias.channel_id WHERE '''
        + repo._json_field(db, 'channel.payload', 'registry_source_id') + '=?) ORDER BY id' + suffix,
        (registry_id, registry_id)).fetchall()


class SourceRegistry:
    """Read and revise shared publisher metadata while preserving its evidence history."""
    def __init__(self, repo):
        self.repo = repo

    def dataset(self, name):
        """Read a database-owned reference dataset with no file fallback."""
        if not isinstance(name, str) or not name:
            raise ValueError('Invalid reference dataset name')
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM reference_datasets WHERE name=?', (name,)).fetchone()
        if row is None:
            raise RegistryNotInitialized('Reference registry has not been imported')
        return json.loads(row['payload'])

    def get(self, source_id):
        """Return the current revision of a discovered publisher."""
        if not isinstance(source_id, str) or not source_id:
            raise ValueError('Invalid registry source')
        with self.repo.connection() as db:
            row = db.execute('SELECT payload,revision,next_check_at,authority_status FROM registry_sources WHERE id=?', (source_id,)).fetchone()
            readiness = reader_status(db, source_id) if row else None
        return {**json.loads(row['payload']), 'revision': row['revision'], 'next_check_at': row['next_check_at'],
                'authority_status': row['authority_status'], 'reader': readiness} if row else None

    def revise(self, entry, expected_revision, reason, next_check_at=0, lease=None, transaction=None):
        """Apply one checked revision atomically, rejecting outdated observations and expired workers."""
        entry = validate_entry(entry)
        if type(expected_revision) is not int or expected_revision < 1 or not isinstance(reason, str) or not reason:
            raise ValueError('Invalid registry revision')
        if type(next_check_at) is not int or next_check_at < 0:
            raise ValueError('Invalid registry verification time')
        stored = {key: value for key, value in entry.items() if key not in ('revision', 'next_check_at', 'reader')}
        encoded, timestamp = json.dumps(stored, ensure_ascii=False), datetime.now(timezone.utc).isoformat()
        with (self.repo.connection() if transaction is None else nullcontext(transaction)) as db:
            if transaction is None and not hasattr(db, 'raw'):
                db.execute('BEGIN IMMEDIATE')
            if lease is not None:
                from .ingestion_routes import guard_routes
                guard_routes(db, lease['kind'], lease['payload'])
            suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
            current = db.execute('SELECT revision FROM registry_sources WHERE id=?' + suffix, (entry['id'],)).fetchone()
            if current is None or current['revision'] != expected_revision:
                raise ValueError('Registry revision changed before verification completed')
            proof = stored.get('authority_evidence')
            if isinstance(proof, dict) and proof.get('method') == 'archived_gazette_portal_edition':
                from .ingestion_portal_probe import verify_portal_authority
                if verify_portal_authority(db, stored, proof) is None:
                    raise ValueError('Gazette portal edition proof is no longer current')
            synchronize_channel(db, entry)
            if reason == 'protocol_sample_validation':
                validate_reader_result(db, entry, entry['protocol_validation'])
            if lease is not None:
                verify_lease(db, lease)
            geo = entry['geography']
            row = db.execute('''UPDATE registry_sources SET payload=?,revision=revision+1,next_check_at=?,updated_at=?,
                url=?,jurisdiction=?,branch=?,state=?,municipality_id=?,authority_status=?
                WHERE id=? AND revision=? RETURNING revision''',
                (encoded, next_check_at, timestamp, entry['url'], entry['jurisdiction'], entry['branch'],
                 geo['state'], geo['municipality_id'], entry.get('authority_status', 'seeded'), entry['id'], expected_revision)).fetchone()
            if row is None:
                raise ValueError('Registry revision changed before verification completed')
            db.execute('INSERT INTO registry_source_revisions VALUES (?,?,?,?,?)',
                       (entry['id'], row['revision'], encoded, reason, timestamp))
            from .ingestion_employers import index_employer
            index_employer(db, stored)
            _lock_registry_dependents(db, self.repo, entry['id'])
            db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation)
                SELECT workspace_id,1 FROM ingestion_employer_dependencies WHERE registry_id=?
                ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''', (entry['id'],))
            db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation)
                SELECT DISTINCT link.workspace_id,1 FROM workspace_record_links link
                JOIN ingestion_channel_aliases alias ON alias.source_id=link.source_id
                JOIN ingestion_channels channel ON channel.id=alias.channel_id WHERE '''
                + self.repo._json_field(db, 'channel.payload', 'registry_source_id') + '''=?
                ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''', (entry['id'],))

    def discover(self, entry, lease=None, transaction=None):
        """Insert an evidenced candidate without overwriting a previously reviewed source."""
        entry = {**validate_entry(entry), 'authority_status': 'pending', 'definition': None}
        now = datetime.now(timezone.utc).isoformat()
        geo, encoded = entry['geography'], json.dumps(entry, ensure_ascii=False)
        with (self.repo.connection() if transaction is None else nullcontext(transaction)) as db:
            if transaction is None and not hasattr(db, 'raw'):
                db.execute('BEGIN IMMEDIATE')
            if lease is not None:
                from .ingestion_routes import guard_routes
                guard_routes(db, lease['kind'], lease['payload'])
            if hasattr(db, 'raw'):
                scope = [entry['url'], entry['jurisdiction'], entry['branch'], geo['state'], geo['municipality_id'], entry['kind']]
                key = hashlib.sha256(('registry-publisher:' + json.dumps(scope)).encode()).digest()[:8]
                db.execute('SELECT pg_advisory_xact_lock(?)', (int.from_bytes(key, 'big', signed=True),))
            # One official portal can be both a gazette and an institution publisher.
            existing = db.execute('''SELECT id FROM registry_sources WHERE url=? AND jurisdiction=? AND branch=?
                AND state IS NOT DISTINCT FROM ? AND municipality_id IS NOT DISTINCT FROM ? AND '''
                + self.repo._json_field(db, 'payload', 'kind') + '=? LIMIT 1',
                (entry['url'], entry['jurisdiction'], entry['branch'], geo['state'], geo['municipality_id'], entry['kind'])).fetchone()
            if existing:
                return False
            row = db.execute('''INSERT INTO registry_sources
                (id,jurisdiction,branch,state,municipality_id,url,payload,updated_at,authority_status) VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO NOTHING RETURNING id''',
                (entry['id'], entry['jurisdiction'], entry['branch'], geo['state'], geo['municipality_id'], entry['url'], encoded, now, 'pending')).fetchone()
            if row:
                synchronize_channel(db, entry)
                db.execute('INSERT INTO registry_source_revisions VALUES (?,?,?,?,?)', (entry['id'], 1, encoded, 'discovery', now))
                db.execute('INSERT INTO source_validation_tasks(source_id) VALUES (?) ON CONFLICT(source_id) DO NOTHING', (entry['id'],))
            if lease is not None:
                verify_lease(db, lease)
        return row is not None

    def due(self, now=None, limit=100):
        """Read bounded national verification work independently of individual collection subscriptions."""
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('Invalid registry batch size')
        with self.repo.connection() as db:
            return [row['id'] for row in db.execute('''SELECT id FROM registry_sources WHERE next_check_at<=? AND authority_status IN ('seeded','approved')
                ORDER BY next_check_at,id LIMIT ?''', (int(time.time()) if now is None else int(now), limit))]

    def identity_for(self, entry):
        """Resolve the URL for its exact publisher role, jurisdiction and power."""
        entry = validate_entry(entry)
        geo = entry['geography']
        with self.repo.connection() as db:
            row = db.execute('''SELECT id FROM registry_sources WHERE url=? AND jurisdiction=? AND branch=?
                AND state IS NOT DISTINCT FROM ? AND municipality_id IS NOT DISTINCT FROM ? AND '''
                + self.repo._json_field(db, 'payload', 'kind') + '=? LIMIT 1',
                (entry['url'], entry['jurisdiction'], entry['branch'], geo['state'], geo['municipality_id'], entry['kind'])).fetchone()
        return row['id'] if row else None

    def directory(self, preferences):
        """Resolve the live database registry for the account's selected geography and powers."""
        if not isinstance(preferences, dict):
            raise ValueError('Invalid reference scope')
        scopes = preferences.get('scopes', [])
        regions = [state['code'] for state in preferences.get('states', [])]
        cities = [city['id'] for state in preferences.get('states', []) for city in state['cities']]
        filters, values = ['1=0'], []
        for scope, column, identities in (('federal', None, []), ('state', 'state', regions), ('municipal', 'municipality_id', cities)):
            if scope in scopes and (column is None or identities):
                filters.append('(jurisdiction=?' + (f' AND {column} IN (' + ','.join('?' for _ in identities) + ')' if column else '') + ')')
                values.extend([scope, *identities])
        with self.repo.connection() as db:
            entries = [json.loads(row['payload']) for row in db.execute(
                "SELECT payload FROM registry_sources WHERE authority_status IN ('seeded','approved') AND (" + ' OR '.join(filters) + ')', tuple(values))]
        from reference_data import source_directory
        metadata = self.dataset('official_sources.json')
        result = source_directory(preferences, dataset={**metadata, 'sources': entries, 'summary': self.summary()})
        for item in result['items']:
            if item['definition'] is not None:
                item['definition']['registry_id'] = item['id']
        return result

    def resolve(self, sources):
        """Refresh subscribed mappings while retaining account-level activation and custom definitions."""
        if not isinstance(sources, list):
            raise ValueError('Invalid source subscriptions')
        identifiers = [source['registry_id'] for source in sources if 'registry_id' in source]
        if not identifiers:
            return sources
        slots = ','.join('?' for _ in identifiers)
        with self.repo.connection() as db:
            entries = {row['id']: json.loads(row['payload']) for row in db.execute(
                f"SELECT id,payload FROM registry_sources WHERE authority_status IN ('seeded','approved') AND id IN ({slots})", tuple(identifiers))}
        resolved = []
        for source in sources:
            if 'registry_id' not in source:
                resolved.append(source)
                continue
            current = entries.get(source['registry_id'])
            if current is None or current['definition'] is None:
                resolved.append({**source, 'enabled': False})
                continue
            definition = validate_source(current['definition'])
            resolved.append({**definition, 'enabled': source['enabled'] and definition['enabled'],
                             'registry_id': source['registry_id']})
        return resolved

    def summary(self):
        """Compute current national counts from operational rows, including unresolved localities."""
        with self.repo.connection() as db:
            places = {row['kind']: row['count'] for row in db.execute('SELECT kind,COUNT(*) AS count FROM registry_territories GROUP BY kind')}
            row = db.execute('''SELECT COUNT(*) AS total,COUNT(DISTINCT municipality_id) AS cities FROM registry_sources
                WHERE authority_status IN ('seeded','approved') ''').fetchone()
            pending = db.execute("SELECT COUNT(*) AS count FROM registry_sources WHERE authority_status='pending'").fetchone()['count']
        municipalities = places.get('municipal', 0)
        return {'states': places.get('state', 0), 'municipalities': municipalities, 'sources': row['total'],
                'municipalities_with_discovered_sources': row['cities'],
                'municipalities_without_discovered_sources': municipalities - row['cities'],
                'pending_candidates': pending, 'verified_collectors': 0, 'complete': False}

    def pending(self, limit=100):
        """Read unapproved candidates for human review without scheduling them as official sources."""
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('Invalid review batch size')
        with self.repo.connection() as db:
            rows = db.execute("SELECT payload,revision FROM registry_sources WHERE authority_status='pending' ORDER BY updated_at LIMIT ?", (limit,))
            return [{**json.loads(row['payload']), 'revision': row['revision']} for row in rows]
