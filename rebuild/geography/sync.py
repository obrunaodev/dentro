"""Atomically synchronize validated IBGE geography into the iaia authority."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from rebuild.geography.normalize import normalize
from rebuild.geography.source import MAX_SNAPSHOT, ROOT, decode


def connect():
    """Open only the iaia PostgreSQL application role with bounded operations."""
    settings = conninfo_to_dict(os.environ['DATABASE_DSN'])
    if (set(settings) != {'host', 'port', 'dbname', 'user'} or settings['dbname'] != 'dentro_iaia'
            or settings['user'] != 'dentro_iaia_app' or settings['port'] != '5432'
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', settings['host'])):
        raise ValueError('Only the iaia application database is permitted')
    password = Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()
    if not re.fullmatch('[a-f0-9]{64}', password):
        raise ValueError('Invalid iaia application secret')
    return psycopg.connect(**settings, password=password, connect_timeout=2, autocommit=True,
                          application_name='dentro-rebuild-c11',
                          options='-c statement_timeout=15000 -c lock_timeout=3000 -c idle_in_transaction_session_timeout=15000')


def load(path):
    """Read one bounded immutable capture and apply reviewed classifications."""
    if not isinstance(path, Path) or not path.is_file() or path.stat().st_size > MAX_SNAPSHOT:
        raise ValueError('Invalid geography source file')
    return normalize(decode(path.read_bytes()), (ROOT / 'classifications.json').read_bytes())


def synchronize(connection, snapshot):
    """Commit provenance and all geography rows together, retaining prior IDs."""
    if not isinstance(connection, psycopg.Connection) or not isinstance(snapshot, dict):
        raise ValueError('Connection and validated snapshot are required')
    with connection.transaction():
        identity = connection.execute("SELECT current_database(), current_user, current_setting('server_version_num')::int").fetchone()
        if identity[:2] != ('dentro_iaia', 'dentro_iaia_app') or not 160000 <= identity[2] < 170000:
            raise ValueError('iaia PostgreSQL 16 application identity required')
        connection.execute('SELECT pg_advisory_xact_lock(1313011)')
        existing = {row[0]: tuple(row[1:]) for row in connection.execute(
            'SELECT geography_id, name, abbreviation, kind, parent_id FROM public.dentro_iaia_geography').fetchall()}
        if set(existing) - {node['geography_id'] for node in snapshot['nodes']}:
            raise ValueError('Existing territory omitted; retirement needs explicit reconciliation')
        material_change = any(existing.get(node['geography_id']) != tuple(node[key] for key in ('name', 'abbreviation', 'kind', 'parent_id'))
                              for node in snapshot['nodes'])
        latest = connection.execute('SELECT max(last_retrieved_at) FROM public.dentro_iaia_geography_check').fetchone()[0]
        # Overlapping source cohorts cannot establish which changed label is newer.
        if material_change and latest is not None and snapshot['first_retrieved_at'] <= latest:
            raise ValueError('Stale or overlapping source cohort; capture fresh official data')
        connection.execute('''INSERT INTO public.dentro_iaia_geography_snapshot
            (snapshot_digest, first_retrieved_at, last_retrieved_at, source_documents, classification, counts)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (snapshot_digest) DO NOTHING''',
            (snapshot['snapshot_digest'], snapshot['first_retrieved_at'], snapshot['last_retrieved_at'],
             Jsonb(snapshot['documents']), Jsonb(snapshot['classification']), Jsonb(snapshot['counts'])))
        changed = write_nodes(connection, snapshot)
        connection.execute('''INSERT INTO public.dentro_iaia_geography_check
            (snapshot_digest, first_retrieved_at, last_retrieved_at) VALUES (%s,%s,%s)''',
            (snapshot['snapshot_digest'], snapshot['first_retrieved_at'], snapshot['last_retrieved_at']))
    return {**snapshot['counts'], 'snapshot_digest': snapshot['snapshot_digest'],
            'inserted': len(snapshot['nodes']) - len(existing), 'changed': changed}


def write_nodes(connection, snapshot):
    rows = [(node['geography_id'], node['level'], node['ibge_code'], node['name'], node['abbreviation'],
             node['kind'], node['parent_id'], snapshot['snapshot_digest'], snapshot['snapshot_digest'])
            for node in snapshot['nodes']]
    with connection.cursor() as cursor:
        cursor.executemany('''INSERT INTO public.dentro_iaia_geography
            (geography_id, level, ibge_code, name, abbreviation, kind, parent_id, first_snapshot, last_snapshot)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (geography_id) DO UPDATE SET name=EXCLUDED.name, abbreviation=EXCLUDED.abbreviation,
                kind=EXCLUDED.kind, parent_id=EXCLUDED.parent_id, last_snapshot=EXCLUDED.last_snapshot
            WHERE (dentro_iaia_geography.name, dentro_iaia_geography.abbreviation, dentro_iaia_geography.kind,
                   dentro_iaia_geography.parent_id)
                IS DISTINCT FROM (EXCLUDED.name, EXCLUDED.abbreviation, EXCLUDED.kind, EXCLUDED.parent_id)''', rows)
        return cursor.rowcount


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    args = parser.parse_args()
    try:
        snapshot = load(args.snapshot)
        with connect() as connection:
            result = synchronize(connection, snapshot)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, psycopg.Error):
        print('Geography sync failed: source, configuration or PostgreSQL operation rejected', file=sys.stderr)
        return 1
    print('PASS: geography synchronized ' + json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
