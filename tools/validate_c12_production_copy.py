"""Validate additive upgrades and the C12 canary only in an explicitly isolated physical copy."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
import unittest

import psycopg
from psycopg import sql
from app.postgres import PostgresRepository
from tools.replay_c12_cgu_allocation import AllocationReplay


TABLES = ('contest_workspaces', 'opportunities', 'registry_sources', 'source_observations', 'worker_jobs')
COPY_CONNINFO = 'host=127.0.0.1'


def _private_snapshot(connection, original_users, expected=None):
    """Hash existing users' rows without emitting profile, document or session contents."""
    rows = connection.execute("""SELECT table_name,column_name FROM information_schema.columns
        WHERE table_schema=current_schema() AND column_name IN ('user_id','owner_id') AND data_type IN ('bigint','integer')
        ORDER BY table_name,column_name""").fetchall()
    result = {}
    definitions = [('users', 'id'), *rows] if expected is None else [key.rsplit('.', 1) for key in expected]
    for table, column in definitions:
        statement = sql.SQL('SELECT row_to_json(t) FROM {} t WHERE {}=ANY(%s) ORDER BY row_to_json(t)::text').format(
            sql.Identifier(table), sql.Identifier(column))
        values = [row[0] for row in connection.execute(statement, (original_users,)).fetchall()]
        key = table + '.' + column
        columns = (sorted(values[0]) if values else []) if expected is None else expected[key]['columns']
        projected = [{field: value[field] for field in columns} for value in values]
        digest = hashlib.sha256(json.dumps(projected, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        result[key] = {'rows': len(values), 'sha256': digest, 'columns': columns}
    return result


def _baseline(connection):
    """Record exact row counts and the original account cohort before migration."""
    original_users = [row[0] for row in connection.execute('SELECT id FROM users ORDER BY id')]
    counts = {table: connection.execute(sql.SQL('SELECT COUNT(*) FROM {}').format(sql.Identifier(table))).fetchone()[0]
              for table in TABLES}
    return original_users, counts, _private_snapshot(connection, original_users)


def main():
    """Exercise migration twice and run a full official-evidence canary on the copied data."""
    if os.environ.get('DENTRO_C12_ISOLATED_COPY') != '1' or os.environ.get('PGHOST') != '127.0.0.1':
        raise ValueError('Validation requires the explicit isolated-copy network and environment')
    marker = json.loads(Path('/validation/verified-copy.json').read_text())
    if marker.get('physical_backup_verified') is not True:
        raise ValueError('The physical database copy has not passed pg_verifybackup')
    if marker.get('page_checksums_verified') is not True:
        raise ValueError('The offline database copy has not passed pg_checksums')
    started = time.monotonic()
    with psycopg.connect(COPY_CONNINFO) as db:
        db.execute('SET TRANSACTION READ ONLY')
        original_users, counts, private = _baseline(db)
        before_version = db.execute('SELECT MAX(version) FROM ingestion_schema_versions').fetchone()[0]
    repo = PostgresRepository(COPY_CONNINFO)
    PostgresRepository(COPY_CONNINFO)
    with psycopg.connect(COPY_CONNINFO) as db:
        db.execute('SET TRANSACTION READ ONLY')
        after_users, after_counts, _ = _baseline(db)
        after_private = _private_snapshot(db, original_users, private)
        version = db.execute('SELECT MAX(version) FROM ingestion_schema_versions').fetchone()[0]
    if counts != after_counts or original_users != after_users or private != after_private:
        raise ValueError('Additive migration changed existing rows or private account data')
    if version < 44:
        raise ValueError('The allocation recheck migration did not apply')
    with repo.connection() as db:
        # Only the copy's old jobs of the exact canary kinds are fenced off.
        # Other legacy work and every original payload remain available for later migration audits.
        kinds = ('research', 'catalog_publish', 'ingestion_listing', 'ingestion_admission', 'ingestion_inspection',
                 'ingestion_inspection_cpu', 'ingestion_resource_refresh', 'ingestion_fetch', 'ingestion_materialize',
                 'ingestion_reconcile', 'ingestion_layout', 'ingestion_facts', 'ingestion_project')
        quarantined = db.execute("UPDATE worker_jobs SET state='cancelled',last_error='c12_isolated_copy_quarantine' "
            + "WHERE state IN ('queued','running') AND kind IN (" + ','.join('?' for _ in kinds) + ')', kinds).rowcount
    AllocationReplay.repository = staticmethod(lambda path: repo)
    outcome = unittest.TextTestRunner().run(unittest.TestSuite([AllocationReplay()]))
    if not outcome.wasSuccessful():
        raise ValueError('Production-copy C12 canary failed')
    with psycopg.connect(COPY_CONNINFO) as db:
        db.execute('SET TRANSACTION READ ONLY')
        preserved = _private_snapshot(db, original_users, private) == private
        selected = db.execute('SELECT COUNT(*) FROM authorization_allocation_watches').fetchone()[0]
    if not preserved:
        raise ValueError('The canary changed original private account data')
    receipt = {'validated_at': datetime.now(timezone.utc).isoformat(), 'database_copy': 'full_physical_snapshot',
        'physical_backup_verified': True, 'page_checksums_verified': True,
        'schema_before': before_version, 'schema_after': version,
        'migration_idempotent': True, 'baseline_counts': counts, 'original_accounts_preserved': preserved,
        'private_checksums': private, 'copy_only_quarantined_jobs': quarantined,
        'allocation_watches_after_canary': selected, 'canary_passed': True,
        'seconds': round(time.monotonic() - started, 3),
        'boundary': 'Copy validation; no production migration, backlog cutover, deployment or GPU execution'}
    Path('/out/production-validation.json').write_text(json.dumps(receipt, indent=2))
    print(json.dumps({key: value for key, value in receipt.items() if key != 'private_checksums'}), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
