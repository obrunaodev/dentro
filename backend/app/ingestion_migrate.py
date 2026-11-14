"""Preview and backfill immutable inputs without replaying legacy attachment work."""
import argparse
import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from .ingestion_resources import store_version
from .ingestion_retirement import _legacy_job_filter, retire_jobs
from .ingestion_routes import RouteChanged, _lock_routes, set_route
from .ingestion_storage import encode, identifier, transaction
from .postgres import Connection, open_repository, row_factory

MAX_LEGACY_METADATA_BYTES = 32 * 1024 * 1024


class ReadOnlyRepository:
    """Open an existing database without constructor migrations or file creation."""
    def __init__(self, database_url, sqlite_path=None):
        from .postgres import require_database_url
        if database_url:
            self.database_url, self.path = require_database_url(database_url), None
        elif sqlite_path is not None:
            self.database_url, self.path = None, Path(sqlite_path).resolve(strict=True)
        else:
            raise ValueError('DATABASE_URL or an explicit legacy SQLite input is required')

    @contextmanager
    def connection(self):
        if self.database_url:
            import psycopg
            with psycopg.connect(self.database_url, row_factory=row_factory) as db:
                db.execute('SET TRANSACTION READ ONLY')
                yield Connection(db)
        else:
            db = sqlite3.connect('file:' + quote(str(self.path)) + '?mode=ro', uri=True)
            db.row_factory = sqlite3.Row
            try:
                yield db
            finally:
                db.close()


def preview(repo):
    """Read a bounded metadata summary without changing data, jobs or schema."""
    with repo.connection() as db:
        counts = {name: db.execute('SELECT COUNT(*) FROM ' + name).fetchone()[0]
                  for name in ('linked_resources', 'linked_resource_origins', 'contest_workspaces',
                               'source_observations', 'users', 'documents', 'saved')}
        counts['legacy_pending_jobs'] = db.execute("""SELECT COUNT(*) FROM worker_jobs
            WHERE kind IN ('document_links','contest_download','document_link_attach','contest_attach')
            AND state IN ('queued','running')""").fetchone()[0]
        counts['active_legacy_leases'] = db.execute("""SELECT COUNT(*) FROM worker_jobs
            WHERE kind IN ('document_links','contest_download','document_link_attach','contest_attach')
            AND state='running' AND lease_until>?""", (int(time.time()),)).fetchone()[0]
        predicate, args = _legacy_job_filter(db)
        jobs = [dict(row) for row in db.execute('SELECT kind,state,COUNT(*) AS count FROM worker_jobs WHERE (' +
            predicate + ') GROUP BY kind,state ORDER BY kind,state', args).fetchall()]
    return {'mode': 'preview', 'counts': counts,
            'ownership_policy': 'Legacy URL/workspace membership alone does not prove document ownership',
            'legacy_jobs_by_kind_state': jobs, 'writes': 0}


def apply_batch(repo, migration_id, batch_size=100):
    """Resume an additive metadata backfill only while shared processing is paused."""
    identifier(migration_id)
    if type(batch_size) is not int or not 1 <= batch_size <= 1000:
        raise ValueError('Invalid migration batch size')
    with transaction(repo) as db:
        _require_paused_resources(db)
        now = int(time.time())
        db.execute('INSERT INTO ingestion_migrations VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING',
                   (migration_id, '', '{}', now, now))
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        migration = db.execute('SELECT cursor,counts FROM ingestion_migrations WHERE id=?' + suffix, (migration_id,)).fetchone()
        rows = db.execute('SELECT resource_key FROM linked_resources WHERE resource_key>? ORDER BY resource_key LIMIT ?',
                          (migration['cursor'], batch_size)).fetchall()
        counts = json.loads(migration['counts'])
        for row in rows:
            outcome, receipt = _import_legacy_row(db, row['resource_key'])
            counts[outcome] = counts.get(outcome, 0) + 1
            db.execute('INSERT INTO ingestion_migration_items VALUES (?,?,?,?)',
                       (migration_id, row['resource_key'], outcome, encode(receipt)))
        cursor = rows[-1]['resource_key'] if rows else migration['cursor']
        db.execute('UPDATE ingestion_migrations SET cursor=?,counts=?,updated_at=? WHERE id=?',
                   (cursor, encode(counts), now, migration_id))
    return {'migration_id': migration_id, 'cursor': cursor, 'counts': counts, 'complete': len(rows) < batch_size}


def _require_paused_resources(db):
    _lock_routes(db, ['shared-resources'])
    route = db.execute("SELECT mode FROM ingestion_routes WHERE id='shared-resources'").fetchone()
    if route is None or route['mode'] != 'paused':
        raise RouteChanged('Pause the shared-resources route after draining compatible workers before migration')
    active = db.execute("""SELECT 1 FROM worker_jobs WHERE kind IN
        ('document_links','contest_download','document_link_attach','contest_attach','ingestion_reconcile')
        AND state='running' AND lease_until>? LIMIT 1""", (int(time.time()),)).fetchone()
    if active is not None:
        raise ValueError('Migration requires active resource leases to drain')


def _import_legacy_row(db, resource_key):
    size = 'octet_length(document)' if hasattr(db, 'raw') else 'length(CAST(document AS BLOB))'
    # Large legacy records contain extracted page arrays. Read one bounded row at
    # a time, rather than buffering an entire batch of expanded text in memory.
    row = db.execute('SELECT resource_key,' + size + ' AS metadata_bytes,CASE WHEN ' + size + '<=? THEN document END AS document '
        'FROM linked_resources WHERE resource_key=?', (MAX_LEGACY_METADATA_BYTES, resource_key)).fetchone()
    oversized = row['metadata_bytes'] is not None and row['metadata_bytes'] > MAX_LEGACY_METADATA_BYTES
    receipt = {'source_table': 'linked_resources', 'metadata_bytes': row['metadata_bytes'],
               'legacy_document_sha256': hashlib.sha256(row['document'].encode()).hexdigest() if row['document'] is not None else None}
    if oversized:
        return 'metadata_read_limit_exceeded', receipt
    return _import_resource(db, row), receipt


def _import_resource(db, row):
    if row['document'] is None:
        return 'awaiting_download'
    try:
        document = json.loads(row['document'])
        if not isinstance(document, dict):
            raise ValueError('Legacy document metadata must be an object')
        # Original extracted text remains in linked_resources and its ledger. Raw
        # versions retain file receipts, never another copy of all extracted pages.
        document = {key: document[key] for key in ('url', 'sha256', 'archive_key', 'media_type', 'bytes', 'http_evidence') if key in document}
        # Validate before adding state so rejected input leaves no partial imported resource.
        from .ingestion_resources import _validate_version
        _validate_version(document, None, 1)
    except (ValueError, TypeError):
        return 'invalid_metadata'
    db.execute('INSERT INTO ingestion_resource_state(resource_key) VALUES (?) ON CONFLICT DO NOTHING', (row['resource_key'],))
    store_version(db, row['resource_key'], document)
    return 'version_retained_ownership_unresolved'


def repair_invalid_metadata(repo, migration_id, batch_size=100):
    """Revisit rejected legacy metadata in a separate bounded, resumable audit journal."""
    identifier(migration_id)
    if type(batch_size) is not int or not 1 <= batch_size <= 1000:
        raise ValueError('Invalid metadata repair batch size')
    key, now = identifier('metadata-repair:' + migration_id), int(time.time())
    with transaction(repo) as db:
        _require_paused_resources(db)
        if db.execute('SELECT 1 FROM ingestion_migrations WHERE id=?', (migration_id,)).fetchone() is None:
            raise ValueError('Metadata repair requires an existing migration')
        db.execute('INSERT INTO ingestion_migrations VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING', (key, '', '{}', now, now))
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        checkpoint = db.execute('SELECT cursor,counts FROM ingestion_migrations WHERE id=?' + suffix, (key,)).fetchone()
        rows = db.execute('''SELECT item_key FROM ingestion_migration_items WHERE migration_id=?
            AND outcome IN ('invalid_metadata','metadata_read_limit_exceeded') AND item_key>? ORDER BY item_key LIMIT ?''',
            (migration_id, checkpoint['cursor'], batch_size)).fetchall()
        counts = json.loads(checkpoint['counts'])
        for row in rows:
            outcome, receipt = _import_legacy_row(db, row['item_key'])
            counts[outcome] = counts.get(outcome, 0) + 1
            db.execute('INSERT INTO ingestion_migration_items VALUES (?,?,?,?)', (key, row['item_key'], outcome, encode(receipt)))
        cursor = rows[-1]['item_key'] if rows else checkpoint['cursor']
        db.execute('UPDATE ingestion_migrations SET cursor=?,counts=?,updated_at=? WHERE id=?', (cursor, encode(counts), now, key))
    return {'migration_id': key, 'cursor': cursor, 'counts': counts, 'complete': len(rows) < batch_size}


def main():
    """Expose explicit preview, schema, route and resumable apply maintenance actions."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--legacy-sqlite',type=Path,help='Explicit read-only legacy file for preview only')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('preview')
    commands.add_parser('schema')
    channels = commands.add_parser('channels')
    channels.add_argument('--after', default='')
    channels.add_argument('--batch-size', type=int, default=100)
    apply = commands.add_parser('apply')
    apply.add_argument('--migration-id', required=True)
    apply.add_argument('--batch-size', type=int, default=100)
    repair = commands.add_parser('repair-metadata')
    repair.add_argument('--migration-id', required=True)
    repair.add_argument('--batch-size', type=int, default=100)
    retire = commands.add_parser('retire-jobs')
    retire.add_argument('--migration-id', required=True)
    retire.add_argument('--reason', required=True)
    retire.add_argument('--batch-size', type=int, default=100)
    checkpoint = commands.add_parser('catalog-checkpoint')
    checkpoint.add_argument('--checkpoint-id', required=True)
    checkpoint.add_argument('--workspace-id', action='append', required=True)
    for name in ('catalog-restore', 'catalog-resume'):
        maintenance = commands.add_parser(name)
        maintenance.add_argument('--checkpoint-id', required=True)
    route = commands.add_parser('route')
    route.add_argument('route_id')
    route.add_argument('mode', choices=('legacy', 'shadow', 'v2', 'paused'))
    route.add_argument('--expected-epoch', type=int, required=True)
    route.add_argument('--reason', required=True)
    args = parser.parse_args()
    directory = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    url = os.environ.get('DATABASE_URL')
    if args.command == 'preview':
        from .postgres import require_database_url
        if args.legacy_sqlite is not None:
            result=preview(ReadOnlyRepository(None,args.legacy_sqlite))
        else:
            result = preview(ReadOnlyRepository(require_database_url(url),directory))
    else:
        if args.legacy_sqlite is not None:parser.error('--legacy-sqlite is read-only and only supports preview')
        repo = open_repository(directory, url)
        if args.command == 'schema':
            with repo.connection() as db:
                version = db.execute('SELECT MAX(version) FROM ingestion_schema_versions').fetchone()[0]
            result = {'schema_version': version, 'activation': 'unchanged'}
        elif args.command == 'route':
            result = {'route_id': args.route_id, 'epoch': set_route(repo, args.route_id, args.mode,
                args.expected_epoch, {'reason': args.reason})}
        elif args.command == 'channels':
            from .ingestion_registry import backfill_channels
            result = backfill_channels(repo, args.after, args.batch_size)
        elif args.command == 'retire-jobs':
            result = retire_jobs(repo, args.migration_id, args.reason, args.batch_size)
        elif args.command == 'repair-metadata':
            result = repair_invalid_metadata(repo, args.migration_id, args.batch_size)
        elif args.command.startswith('catalog-'):
            from .ingestion_cutover import checkpoint_catalog, restore_catalog, resume_catalog
            if args.command == 'catalog-checkpoint':
                result = checkpoint_catalog(repo, args.checkpoint_id, args.workspace_id)
            else:
                handler = restore_catalog if args.command == 'catalog-restore' else resume_catalog
                result = handler(repo, args.checkpoint_id)
        else:
            result = apply_batch(repo, args.migration_id, args.batch_size)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
