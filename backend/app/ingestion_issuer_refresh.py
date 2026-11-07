"""Readmit already discovered records when a verified employing institution becomes available."""
import json
import time

from .ingestion_authority import require_authority
from .ingestion_employers import employer_evidence_current, resolve_employer
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import encode, identifier, identity, transaction
from .job_queue import JobQueue


def dispatch_issuer_refreshes(repo, sources, limit=100, selected=None):
    """Revisit bounded stored identities without fetching pages or resetting inspection budgets."""
    if not isinstance(sources, (set, list, tuple)) or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid issuer refresh scope')
    sources = sorted({identifier(source) for source in sources})
    jobs, remaining = [], limit
    for offset in range(0, len(sources), 500):
        rows = _candidate_batch(repo, sources[offset:offset + 500], remaining)
        for row in rows:
            try:
                workspace = json.loads(row['payload'])
                job = _queue_resolution(repo, workspace)
                if selected is not None:
                    from .ingestion_issuer_followup import follow_gazette_issuer
                    follow_gazette_issuer(repo, workspace, selected)
            except RouteChanged:
                continue
            if job is not None:
                jobs.append(job)
        remaining -= len(rows)
        if remaining == 0:
            break
    return jobs


def _candidate_batch(repo, sources, limit):
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('issuers','',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='issuers'" + suffix).fetchone()[0]
        source = repo._json_field(db, 'workspace.payload', 'identity_evidence', 'source_id')
        version = repo._json_field(db, 'workspace.payload', 'ingestion_version')
        sql = '''SELECT workspace.id,workspace.payload FROM contest_workspaces workspace WHERE workspace.canonical_id IS NULL
            AND workspace.id>? AND ''' + version + "='2' AND " + source + ' IN (' + ','.join('?' for _ in sources) + ') ORDER BY workspace.id LIMIT ?'
        rows = db.execute(sql, (cursor, *sources, limit)).fetchall()
        if not rows and cursor:
            rows = db.execute(sql, ('', *sources, limit)).fetchall()
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='issuers'",
                   (rows[-1]['id'] if rows else '', int(time.time())))
    return rows


def _queue_resolution(repo, workspace):
    evidence = workspace['identity_evidence']
    source, key = evidence['source_id'], evidence['record_key']
    with transaction(repo) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + source], 'v2')
        publisher = require_authority(db, evidence['registry_id'])
        record = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?', (source, key)).fetchone()
        if record is None or record['revision'] != evidence['record_revision']:
            return None
        employer = resolve_employer(db, publisher, json.loads(record['payload']), workspace['notice_id'])
        if employer is None or workspace.get('institution_id') == employer['id'] and employer_evidence_current(db, workspace):
            return None
        payload = {'source_id': source, 'record_key': key, 'record_revision': record['revision'],
                   'issuer_resolution': identity(employer['evidence']), '_ingestion_fence': fence}
        job_key = 'admission:' + source + ':' + key
        job = JobQueue(repo).enqueue('ingestion_admission', job_key, payload, transaction=db)
        previous = db.execute('SELECT id,state,payload FROM worker_jobs WHERE job_key=?', (job_key,)).fetchone()
        if previous['state'] == 'dead' and json.loads(previous['payload']).get('issuer_resolution') != payload['issuer_resolution']:
            db.execute('''UPDATE worker_jobs SET kind='ingestion_admission',state='queued',payload=?,attempts=0,
                available_at=?,last_error=NULL,lease_token=NULL,lease_until=NULL WHERE id=?''',
                (encode(payload), int(time.time()), previous['id']))
            return previous['id']
    return job
