"""Index historical observation metadata in explicit bounded maintenance turns."""
import argparse
import hashlib
import json
import os
import time

from .ingestion_storage import encode, identifier, transaction
from .publication_storage import MAX_RECORD_BYTES
from .observation_inputs import observation_input, recheck_input
from .observation_content import StorageCodecError

MAX_REFERENCES_PER_OBSERVATION = 100


class BackfillInputChanged(RuntimeError):
    """Retry a turn whose checkpoint or source observation changed during preparation."""


def _checkpoint(repo, key):
    with transaction(repo) as db:
        upper = db.execute('SELECT COALESCE(MAX(rowid),0) FROM source_observations').fetchone()[0]
        first = db.execute('SELECT MIN(rowid) FROM source_observations').fetchone()[0]
        initial = min(0, first - 1) if first is not None else 0
        counts = {'kind': 'document_references', 'upper_bound': upper, 'examined': 0,
                  'referenced': 0, 'references': 0, 'empty': 0, 'unresolved': 0}
        now = int(time.time())
        db.execute('INSERT INTO ingestion_migrations VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING',
                   (key, str(initial), encode(counts), now, now))
        row = db.execute('SELECT cursor,counts FROM ingestion_migrations WHERE id=?', (key,)).fetchone()
    counts = json.loads(row['counts'])
    cursor = int(row['cursor'])
    if counts.get('kind') != 'document_references' or cursor > counts['upper_bound']:
        raise ValueError('Checkpoint is not an observation reference backfill')
    return cursor, counts


def _invalid_number(value):
    raise ValueError('Non-JSON numeric constant')


def _parse_observation(row):
    receipt = {'observation_id': row['observation_id'], 'run_id': row['run_id'],
               'source_id': row['source_id'], 'metadata_bytes': row['metadata_bytes'], 'issues': []}
    if row['payload'] is None:
        return [], {**receipt, 'issues': ['metadata_read_limit_exceeded']}
    if not isinstance(row['payload'], str):
        return [], {**receipt, 'issues': ['non_text_metadata']}
    receipt['metadata_sha256'] = hashlib.sha256(row['payload'].encode()).hexdigest()
    try:
        payload = json.loads(row['payload'], parse_constant=_invalid_number)
    except (ValueError, RecursionError):
        return [], {**receipt, 'issues': ['invalid_json']}
    if not isinstance(payload, dict) or not isinstance(payload.get('documents', []), list):
        return [], {**receipt, 'issues': ['invalid_document_inventory']}
    references, invalid = set(), 0
    for document in payload.get('documents', []):
        if not isinstance(document, dict):
            invalid += 1
            continue
        digest, url = document.get('sha256'), document.get('url')
        if (not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest)
                or not isinstance(url, str) or not url or '\x00' in url):
            invalid += 1
            continue
        try:
            url.encode('utf-8')
        except UnicodeEncodeError:
            invalid += 1
            continue
        references.add((digest, url))
        if len(references) > MAX_REFERENCES_PER_OBSERVATION:
            return sorted(references)[:MAX_REFERENCES_PER_OBSERVATION], {
                **receipt, 'issues': ['reference_pair_limit_exceeded'], 'document_count': len(payload['documents'])}
    if invalid:
        receipt.update(issues=['invalid_document_identity'], invalid_documents=invalid)
    return sorted(references), receipt


def _batch_metadata(db, cursor, upper, limit):
    # Explicit maintenance also supports pre-storage historical schemas; runtime
    # workers never infer an inline fallback from a missing storage control row.
    storage = hasattr(db, 'raw') and db.execute("""SELECT EXISTS(SELECT 1 FROM pg_attribute
        WHERE attrelid='source_observations'::regclass AND attname='payload_storage_version'
            AND NOT attisdropped)""").fetchone()[0]
    size = 'octet_length(payload)' if hasattr(db, 'raw') else 'length(CAST(payload AS BLOB))'
    if storage:
        size = 'COALESCE(original_bytes,octet_length(payload))'
    table = ('source_observations LEFT JOIN observation_snapshots ON snapshot_id=payload_snapshot_id'
             if storage else 'source_observations')
    rows = db.execute('SELECT rowid AS observation_id,'+size+' AS metadata_bytes FROM '+table+'''
        WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT ?''', (cursor, upper, limit)).fetchall()
    return storage, rows


def _read_backfill_observation(db, observed, size, storage):
    if storage and size <= MAX_RECORD_BYTES:
        row = observation_input(db, observed)
        if row is not None:
            return {**row, 'observation_id': row['id'], 'metadata_bytes': row['storage_token'].original_bytes}
    else:
        revision = 'o.xmin::text AS observation_xmin,' if hasattr(db, 'raw') else ''
        length = 'octet_length(o.payload)' if hasattr(db, 'raw') else 'length(CAST(o.payload AS BLOB))'
        row = db.execute('''SELECT o.rowid AS observation_id,o.run_id,r.source_id,'''+revision+'''
            CASE WHEN '''+length+'''<=? THEN o.payload END AS payload FROM source_observations o
            JOIN source_runs r ON r.id=o.run_id WHERE o.rowid=?''', (MAX_RECORD_BYTES, observed)).fetchone()
        if row is not None:
            return {**dict(row), 'metadata_bytes': size}
    raise BackfillInputChanged('Observation or owning source disappeared before preparation')


def _prepare_batch(repo, cursor, upper, limit):
    with repo.connection() as db:
        storage, rows = _batch_metadata(db, cursor, upper, limit)
    prepared, consumed = [], 0
    for metadata in rows:
        size = metadata['metadata_bytes']
        if size <= MAX_RECORD_BYTES and consumed + size > MAX_RECORD_BYTES:
            break
        with repo.connection() as db:
            row = _read_backfill_observation(db, metadata['observation_id'], size, storage)
        # Fetch one payload at a time and cap the entire turn, not 100 expanded 32-MiB records.
        if row['payload'] is not None:
            consumed += len(row['payload'].encode() if isinstance(row['payload'], str) else row['payload'])
            if consumed > MAX_RECORD_BYTES:
                raise BackfillInputChanged('Observation grew beyond the prepared turn byte budget')
        references, receipt = _parse_observation(row)
        prepared.append((row, references, receipt))
    return prepared


def _reference_insert(db, row, references, receipt):
    db.execute('SAVEPOINT observation_reference_write')
    try:
        for digest, url in references:
            db.execute('INSERT INTO source_document_references VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
                       (digest, row['observation_id'], row['source_id'], url))
    except Exception as error:
        db.execute('ROLLBACK TO SAVEPOINT observation_reference_write')
        # Only persisted-data/resource errors are unresolved records; operational failures must roll back the turn.
        sqlstate = getattr(error, 'sqlstate', None)
        if sqlstate is None or not (sqlstate.startswith('22') or sqlstate == '54000'):
            raise
        reason = 'reference_data_error' if sqlstate.startswith('22') else 'reference_storage_limit'
        receipt = {**receipt, 'issues': receipt['issues'] + [reason], 'sqlstate': sqlstate}
        references = []
    finally:
        db.execute('RELEASE SAVEPOINT observation_reference_write')
    return references, receipt


def _lock_observation(db, row):
    if row.get('storage_token') is not None:
        try:
            recheck_input(db, row['storage_token'], row['observation_id'], row['source_id'])
        except StorageCodecError as error:
            if error.code != 'storage_changed':
                raise
            raise BackfillInputChanged('Observation storage changed after preparation; retry the bounded turn') from error
        return
    size = 'octet_length(payload)' if hasattr(db, 'raw') else 'length(CAST(payload AS BLOB))'
    lock = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    if hasattr(db, 'raw'):
        # Old-schema maintenance has no storage token. The exact PostgreSQL row
        # version fences its prepared bytes, including oversized unresolved rows,
        # without sending two 16-MiB JSON parameters back through the query parser.
        predicate, params = ' AND xmin::text=?', (row['observation_xmin'],)
    else:
        predicate = ' AND (CAST(? AS TEXT) IS NULL OR payload=?)'
        params = (row['payload'], row['payload'])
    match = db.execute('''SELECT rowid FROM source_observations
        WHERE rowid=? AND run_id=? AND ''' + size + '=?'+predicate+lock,
        (row['observation_id'], row['run_id'], row['metadata_bytes'], *params)).fetchone()
    if match is None:
        raise BackfillInputChanged('Observation changed after preparation; retry the bounded turn')
    # Match ingestion's observation-before-source order; source sharing permits normal reference inserts.
    source = db.execute('SELECT id FROM source_runs WHERE id=? AND source_id=?' +
        (' FOR SHARE' if hasattr(db, 'raw') else ''), (row['run_id'], row['source_id'])).fetchone()
    if source is None:
        raise BackfillInputChanged('Source identity changed after preparation')


def _commit_batch(repo, key, cursor, counts, prepared):
    with transaction(repo) as db:
        lock = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        current = db.execute('SELECT cursor,counts FROM ingestion_migrations WHERE id=?' + lock, (key,)).fetchone()
        if int(current['cursor']) != cursor or json.loads(current['counts']) != counts:
            raise BackfillInputChanged('Another turn advanced the backfill checkpoint')
        for row, references, receipt in prepared:
            _lock_observation(db, row)
            references, receipt = _reference_insert(db, row, references, receipt)
            receipt['references'] = len(references)
            unresolved = bool(receipt['issues'])
            outcome = 'unresolved' if unresolved else 'referenced' if references else 'empty'
            db.execute('INSERT INTO ingestion_migration_items VALUES (?,?,?,?)',
                       (key, str(row['observation_id']), outcome, encode(receipt)))
            counts['examined'] += 1
            counts['referenced'] += bool(references)
            counts['references'] += len(references)
            counts['unresolved'] += unresolved
            counts['empty'] += outcome == 'empty'
        cursor = prepared[-1][0]['observation_id'] if prepared else counts['upper_bound']
        db.execute('UPDATE ingestion_migrations SET cursor=?,counts=?,updated_at=? WHERE id=?',
                   (str(cursor), encode(counts), int(time.time()), key))
    return cursor, counts


def backfill_references(repo, run_id, batch_size=100):
    """Commit at most 100 historical observations and one resumable fixed-ceiling checkpoint."""
    identifier(run_id)
    if len(run_id) > 200 or type(batch_size) is not int or not 1 <= batch_size <= 100:
        raise ValueError('Invalid reference backfill run or batch size')
    key = 'document-references:' + run_id
    cursor, counts = _checkpoint(repo, key)
    if cursor < counts['upper_bound']:
        prepared = _prepare_batch(repo, cursor, counts['upper_bound'], batch_size)
        cursor, counts = _commit_batch(repo, key, cursor, counts.copy(), prepared)
    else:
        prepared = []
    complete = cursor == counts['upper_bound']
    return {'migration_id': key, 'cursor': cursor, **counts, 'processed': len(prepared),
            'complete': complete, 'all_migrated': complete and counts['unresolved'] == 0}


def main():
    """Run one explicit maintenance turn against an existing isolated database, without startup migration."""
    from pathlib import Path
    from .ingestion_supervisor import ExecutionRepository
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--batch-size', type=int, default=100)
    args = parser.parse_args()
    from .postgres import require_database_url
    url = require_database_url(os.environ.get('DENTRO_DATABASE_URL') or os.environ.get('DATABASE_URL'))
    locator = {'database_url': url}
    print(json.dumps(backfill_references(ExecutionRepository(locator), args.run_id, args.batch_size)))


if __name__ == '__main__':
    main()
