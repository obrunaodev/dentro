"""Revisit blocked organizer records when an institution supplies new exact-link evidence."""
import json
import time

from .ingestion_authority import require_authority
from .ingestion_organizers import organizer_inspection_allowed
from .ingestion_registry import reader_status
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import encode, identifier, identity, transaction
from .job_queue import JobQueue


def dispatch_organizer_refreshes(repo, sources, limit=100):
    """Readmit bounded blocked records for selected sources without resetting spent inspection budgets."""
    if not isinstance(sources, (set, list, tuple)) or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid organizer refresh scope')
    sources = sorted({identifier(source) for source in sources})
    jobs, remaining = [], limit
    for offset in range(0, len(sources), 500):
        rows = _candidates(repo, sources[offset:offset + 500], remaining)
        for row in rows:
            try:
                job = _readmit(repo, row)
            except RouteChanged:
                continue
            if job is not None:
                jobs.append(job)
        remaining -= len(rows)
        if remaining == 0:
            break
    return jobs


def _candidates(repo, sources, limit):
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('organizers','[\"\",\"\"]',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        after = json.loads(db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='organizers'" + suffix).fetchone()[0])
        url = repo._json_field(db, 'record.payload', 'url')
        sql = '''SELECT record.source_id,record.record_key,record.revision FROM discovery_records record
            WHERE record.workspace_id IS NULL AND record.outcome='inspection_incomplete'
            AND record.kind NOT IN ('navigation','listing') AND record.source_id IN (''' + ','.join('?' for _ in sources) + ''')
            AND (record.source_id>? OR record.source_id=? AND record.record_key>?)
            AND EXISTS (SELECT 1 FROM ingestion_organizer_links link WHERE link.url=''' + url + ''')
            ORDER BY record.source_id,record.record_key LIMIT ?'''
        rows = db.execute(sql, (*sources, after[0], after[0], after[1], limit)).fetchall()
        if not rows and after != ['', '']:
            rows = db.execute(sql, (*sources, '', '', '', limit)).fetchall()
        cursor = [rows[-1]['source_id'], rows[-1]['record_key']] if rows else ['', '']
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='organizers'", (json.dumps(cursor), int(time.time())))
    return rows


def _readmit(repo, candidate):
    source, key = candidate['source_id'], candidate['record_key']
    with transaction(repo) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + source], 'v2')
        reader = reader_status(db, source)
        if reader['state'] != 'enumeration_ready':
            return None
        channel = db.execute('SELECT payload FROM ingestion_channels WHERE id=?', (reader['channel_id'],)).fetchone()
        publisher = require_authority(db, json.loads(channel['payload'])['registry_source_id'])
        if publisher['kind'] != 'organizer':
            return None
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        row = db.execute('SELECT * FROM discovery_records WHERE source_id=? AND record_key=?' + suffix, (source, key)).fetchone()
        if row is None or row['revision'] != candidate['revision'] or row['workspace_id'] is not None or row['outcome'] != 'inspection_incomplete':
            return None
        record = json.loads(row['payload'])
        if not organizer_inspection_allowed(db, publisher, record):
            return None
        links = [{'id': link['id'], 'record_revision': link['record_revision'], 'fingerprint': identity(json.loads(link['payload']))}
                 for link in db.execute('SELECT id,record_revision,payload FROM ingestion_organizer_links WHERE url=? ORDER BY id LIMIT 33', (record['url'],))]
        resolution = identity({'links': links, 'reader': reader['reader_revision'], 'record': row['revision']})
        job_key = 'admission:' + source + ':' + key
        previous = db.execute('SELECT id,state,payload FROM worker_jobs WHERE job_key=?', (job_key,)).fetchone()
        if previous is not None and (previous['state'] in ('queued', 'running') or json.loads(previous['payload']).get('organizer_resolution') == resolution):
            return None
        payload = {'source_id': source, 'record_key': key, 'record_revision': row['revision'],
                   'organizer_resolution': resolution, '_ingestion_fence': fence}
        job = JobQueue(repo).enqueue('ingestion_admission', job_key, payload, transaction=db)
        if job is None and previous is not None and previous['state'] == 'dead':
            db.execute('''UPDATE worker_jobs SET kind='ingestion_admission',state='queued',payload=?,attempts=0,
                available_at=?,updated_at=?,last_error=NULL,lease_token=NULL,lease_until=NULL WHERE id=?''',
                (encode(payload), int(time.time()), int(time.time()), previous['id']))
            job = previous['id']
        if job is not None:
            db.execute("UPDATE discovery_records SET outcome='needs_inspection' WHERE source_id=? AND record_key=?", (source, key))
    return job
