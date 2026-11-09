"""Capture bounded, non-destructive queue assessments from a frozen database copy."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from contextlib import closing


def create_manifest(repo, path, snapshot_id, as_of):
    """Create a private manifest anchored to the current maximum job ID."""
    if not isinstance(snapshot_id, str) or not snapshot_id.strip() or len(snapshot_id) > 200:
        raise ValueError('A stable frozen-copy identifier is required')
    if type(as_of) is not int or as_of < 0:
        raise ValueError('Invalid assessment time')
    with repo.connection() as db:
        source_snapshot = _source_snapshot(db)
        maximum = db.execute('SELECT id FROM worker_jobs ORDER BY id DESC LIMIT 1').fetchone()
    descriptor = os.open(Path(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)
    with closing(sqlite3.connect(path)) as manifest, manifest:
        manifest.executescript('''CREATE TABLE metadata (snapshot_id TEXT NOT NULL, as_of INTEGER NOT NULL,
            upper_id TEXT NOT NULL, cursor TEXT NOT NULL, complete INTEGER NOT NULL, source_snapshot TEXT NOT NULL,
            duplicate_cursor TEXT NOT NULL, duplicates_complete INTEGER NOT NULL);
            CREATE TABLE jobs (id TEXT PRIMARY KEY, original TEXT NOT NULL, decision TEXT NOT NULL);
            CREATE TABLE attachments (id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, available_at INTEGER NOT NULL);
            CREATE INDEX attachments_group ON attachments(payload_hash,available_at,id);
            CREATE TABLE duplicates (id TEXT PRIMARY KEY, retained_id TEXT NOT NULL, reason TEXT NOT NULL);''')
        manifest.execute("INSERT INTO metadata VALUES (?,?,?,?,0,?,'',0)",
                         (snapshot_id, as_of, maximum['id'] if maximum else '', '', source_snapshot))
    return {'snapshot_id': snapshot_id, 'as_of': as_of, 'upper_id': maximum['id'] if maximum else ''}


def capture_batch(repo, path, snapshot_id, limit=100):
    """Append one ID-ordered batch without modifying the source database."""
    if not isinstance(snapshot_id, str) or not snapshot_id or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid snapshot identifier or batch size')
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=rw', uri=True)) as manifest, manifest:
        manifest.row_factory = sqlite3.Row
        manifest.execute('BEGIN IMMEDIATE')
        meta = manifest.execute('SELECT * FROM metadata').fetchone()
        if meta is None or meta['snapshot_id'] != snapshot_id:
            raise ValueError('Manifest belongs to a different frozen copy')
        if meta['complete']:
            return {'cursor': meta['cursor'], 'captured': 0, 'complete': True}
        with repo.connection() as db:
            if _source_snapshot(db) != meta['source_snapshot']:
                raise ValueError('Frozen database snapshot changed; create a new manifest')
            rows = db.execute('SELECT * FROM worker_jobs WHERE id>? AND id<=? ORDER BY id LIMIT ?',
                              (meta['cursor'], meta['upper_id'], limit)).fetchall()
            origins = _origin_owners(db, rows)
            items = [(dict(row), _decision(db, dict(row), meta['as_of'], origins)) for row in rows]
        manifest.executemany('INSERT INTO jobs VALUES (?,?,?)',
                             [(row['id'], json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False),
                               json.dumps(decision, ensure_ascii=False, sort_keys=True, allow_nan=False))
                              for row, decision in items])
        attachments = [_attachment(row) for row, _ in items]
        manifest.executemany('INSERT INTO attachments VALUES (?,?,?)', [row for row in attachments if row is not None])
        cursor = rows[-1]['id'] if rows else meta['cursor']
        complete = len(rows) < limit or cursor == meta['upper_id']
        manifest.execute('UPDATE metadata SET cursor=?,complete=?', (cursor, int(complete)))
    return {'cursor': cursor, 'captured': len(rows), 'complete': complete}


def _attachment(row):
    if row['state'] != 'queued' or row['kind'] not in ('contest_attach', 'document_link_attach'):
        return None
    try:
        payload = json.loads(row['payload'])
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or any(not isinstance(payload.get(key), str) or not payload[key]
                                           for key in ('origin_key', 'resource_key')):
        return None
    try:
        canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return None
    return (row['id'], hashlib.sha256(canonical.encode()).hexdigest(), row['available_at'])


def assess_duplicates(path, snapshot_id, limit=100):
    """Mark exact queued attachment duplicates after the entire frozen queue is captured."""
    if not isinstance(snapshot_id, str) or not snapshot_id or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid snapshot identifier or batch size')
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=rw', uri=True)) as manifest, manifest:
        manifest.row_factory = sqlite3.Row
        manifest.execute('BEGIN IMMEDIATE')
        meta = manifest.execute('SELECT * FROM metadata').fetchone()
        if meta is None or meta['snapshot_id'] != snapshot_id:
            raise ValueError('Manifest belongs to a different frozen copy')
        if not meta['complete']:
            raise ValueError('Capture the complete queue before assessing duplicates')
        if meta['duplicates_complete']:
            return {'cursor': meta['duplicate_cursor'], 'assessed': 0, 'complete': True}
        rows = manifest.execute('SELECT * FROM attachments WHERE id>? ORDER BY id LIMIT ?',
                                (meta['duplicate_cursor'], limit)).fetchall()
        for row in rows:
            winner = manifest.execute('SELECT id FROM attachments WHERE payload_hash=? ORDER BY available_at,id LIMIT 1',
                                      (row['payload_hash'],)).fetchone()['id']
            if winner != row['id']:
                _record_duplicate(manifest, row['id'], winner)
        cursor = rows[-1]['id'] if rows else meta['duplicate_cursor']
        complete = len(rows) < limit
        manifest.execute('UPDATE metadata SET duplicate_cursor=?,duplicates_complete=?', (cursor, int(complete)))
    return {'cursor': cursor, 'assessed': len(rows), 'complete': complete}


def _record_duplicate(manifest, candidate, winner):
    rows = manifest.execute('SELECT id,original FROM jobs WHERE id IN (?,?)', (candidate, winner)).fetchall()
    originals = {row['id']: json.loads(row['original']) for row in rows}
    if json.loads(originals[candidate]['payload']) != json.loads(originals[winner]['payload']):
        raise ValueError('Attachment payload hash collision')
    manifest.execute('INSERT INTO duplicates VALUES (?,?,?)',
                     (candidate, winner, 'same_queued_attachment_payload'))


def _source_snapshot(db):
    if hasattr(db, 'raw'):
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        return db.execute('SELECT txid_current_snapshot()::text AS snapshot').fetchone()['snapshot']
    db.execute('BEGIN')
    return 'sqlite_frozen_copy_required'


def _origin_owners(db, rows):
    keys = set()
    for row in rows:
        try:
            payload = json.loads(row['payload'])
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get('origin_key'), str):
            keys.add(payload['origin_key'])
    ordered = sorted(keys)
    result = {}
    for start in range(0, len(ordered), 500):
        batch = ordered[start:start + 500]
        marks = ','.join('?' for _ in batch)
        matches = db.execute('''SELECT o.origin_key,o.resource_key,s.source_id,
            st.raw_revision,st.semantic_generation FROM linked_resource_origins o
            JOIN source_observations p ON p.rowid=o.observation_id
            JOIN source_runs s ON s.id=p.run_id
            LEFT JOIN ingestion_resource_state st ON st.resource_key=o.resource_key
            WHERE o.origin_key IN (''' + marks + ')', batch).fetchall()
        result.update({row['origin_key']: dict(row) for row in matches})
    return result


def _decision(db, row, as_of, origins):
    try:
        payload = json.loads(row['payload'])
    except (TypeError, ValueError):
        payload = None
    result = {'classification': 'ambiguous', 'reason': 'ownership_or_generation_not_proven',
              'kind': row['kind'], 'state': row['state'], 'source_id': None,
              'origin_evidence': None, 'association': None}
    if row['state'] == 'running' and row['lease_until'] is not None and row['lease_until'] > as_of:
        result.update(classification='live_lease', reason='lease_active_at_assessment_time')
        if isinstance(payload, dict) and isinstance(payload.get('source_id'), str):
            result['source_id'] = payload['source_id']
        return result
    if not isinstance(payload, dict):
        result['reason'] = 'invalid_job_payload'
        return result
    if isinstance(payload.get('source_id'), str):
        result['source_id'] = payload['source_id']
    origin_key = payload.get('origin_key')
    origin = origins.get(origin_key) if isinstance(origin_key, str) else None
    if origin is not None and origin['resource_key'] == payload.get('resource_key'):
        result['origin_evidence'] = origin
        if result['source_id'] is None:
            result['source_id'] = origin['source_id']
        elif result['source_id'] != origin['source_id']:
            result['reason'] = 'payload_source_conflicts_with_origin'
            return result
    association_id = payload.get('association_id')
    if (row['kind'] not in ('ingestion_reconcile', 'ingestion_layout', 'ingestion_ocr')
            or not isinstance(association_id, str) or row['job_key'] != 'contest_resource:' + association_id):
        return result
    association = db.execute('''SELECT id,workspace_id,resource_key,unit_key,desired_generation,
        applied_generation,state,desired_input FROM contest_resources WHERE id=?''', (association_id,)).fetchone()
    if association is None:
        result['reason'] = 'canonical_association_missing'
        return result
    proof = dict(association)
    result['association'] = proof
    try:
        desired = json.loads(proof['desired_input'])
    except (TypeError, ValueError):
        result['reason'] = 'invalid_association_input'
        return result
    if not isinstance(desired, dict) or not isinstance(desired.get('_ingestion_fence'), dict):
        result['reason'] = 'association_fence_missing'
    elif payload.get('_ingestion_fence') != desired['_ingestion_fence']:
        result['reason'] = 'job_fence_differs_from_association'
    elif payload.get('source_id') != desired.get('source_id') or not isinstance(desired.get('source_id'), str):
        result['reason'] = 'association_source_not_proven'
    elif not _current_routes(db, desired['_ingestion_fence'], desired['source_id']):
        result['reason'] = 'association_routes_not_current'
    elif proof['desired_generation'] == proof['applied_generation']:
        result.update(classification='already_applied', reason='canonical_generation_already_applied')
    elif row['state'] == 'queued' and proof['state'] == 'ready':
        result.update(classification='necessary', reason='canonical_generation_pending')
    else:
        result['reason'] = 'canonical_work_requires_further_assessment'
    return result


def _current_routes(db, fence, source_id):
    routes = fence.get('routes')
    required = {'shared-resources', 'source:' + source_id}
    if fence.get('protocol') != 'v2' or not isinstance(routes, dict) or not required.issubset(routes):
        return False
    for route_id, epoch in routes.items():
        if not isinstance(route_id, str) or type(epoch) is not int:
            return False
        current = db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?', (route_id,)).fetchone()
        if current is None or current['mode'] != 'v2' or current['epoch'] != epoch:
            return False
    return True


def manifest_summary(path):
    """Return counts without exposing stored payloads or source data."""
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as manifest:
        meta = manifest.execute('''SELECT snapshot_id,as_of,upper_id,cursor,complete,
            duplicate_cursor,duplicates_complete FROM metadata''').fetchone()
        counts = manifest.execute('''SELECT json_extract(decision,'$.classification'),json_extract(decision,'$.kind'),
            json_extract(decision,'$.state'),COUNT(*) FROM jobs GROUP BY 1,2,3 ORDER BY 1,2,3''').fetchall()
        duplicate_count = manifest.execute('SELECT COUNT(*) FROM duplicates').fetchone()[0]
    return {'snapshot_id': meta[0], 'as_of': meta[1], 'upper_id': meta[2], 'cursor': meta[3],
            'complete': bool(meta[4]), 'duplicate_cursor': meta[5], 'duplicates_complete': bool(meta[6]),
            'duplicate_candidates': duplicate_count, 'counts': [{'classification': row[0], 'kind': row[1],
            'state': row[2], 'count': row[3]} for row in counts]}
