"""Atomically persist reviewed institutional seeds in the iaia authority."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

from rebuild.institutions.normalize import normalize
from rebuild.institutions.source import MAX_CAPTURE, ROOT, decode

FIELDS = ('name', 'government_level', 'power', 'institution_type', 'autonomy', 'administration',
          'jurisdiction_id', 'jurisdiction_basis', 'provenance_kind', 'discovery_status', 'evidence')


def boundary(connection):
    """Require an idle iaia app connection so fetches cannot retain SQL locks."""
    if not isinstance(connection, psycopg.Connection) or connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('Idle PostgreSQL connection required')
    if connection.info.dbname != 'dentro_iaia' or connection.info.user != 'dentro_iaia_app':
        raise ValueError('iaia application authority required')



def connect():
    """Open only the iaia application authority with bounded PostgreSQL operations."""
    settings = conninfo_to_dict(os.environ['DATABASE_DSN'])
    if (set(settings) != {'host', 'port', 'dbname', 'user'} or settings['dbname'] != 'dentro_iaia'
            or settings['user'] != 'dentro_iaia_app' or settings['port'] != '5432'
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', settings['host'])):
        raise ValueError('Only the iaia application database is permitted')
    password = Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()
    if not re.fullmatch('[a-f0-9]{64}', password):
        raise ValueError('Invalid iaia application secret')
    return psycopg.connect(**settings, password=password, connect_timeout=2, autocommit=True,
                          application_name='dentro-rebuild-c12',
                          options='-c statement_timeout=15000 -c lock_timeout=3000 -c idle_in_transaction_session_timeout=15000')


def load(path):
    """Load bounded exact evidence and the checked-in reviewed seed registry."""
    if not isinstance(path, Path) or not path.is_file() or not 0 < path.stat().st_size <= MAX_CAPTURE:
        raise ValueError('Invalid institution capture file')
    capture = decode(path.read_bytes())
    registry = decode((ROOT / 'seeds.json').read_bytes())
    normalize(capture, registry)
    return capture, registry


def jurisdictions(connection, records):
    references = {row['jurisdiction_id'] for row in records if row['jurisdiction_id'] is not None}
    existing = dict(connection.execute('SELECT geography_id, kind FROM public.dentro_iaia_geography WHERE geography_id = ANY(%s)',
                                       (list(references),)).fetchall())
    if set(existing) != references:
        raise ValueError('Jurisdiction references missing imported geography')
    for record in records:
        identity, level = record['jurisdiction_id'], record['government_level']
        if identity is None:
            continue
        kind = existing[identity]
        # Employer ownership and territorial competence are independent: state courts can have city scope.
        if level == 'municipal' and kind != 'municipality':
            raise ValueError('Jurisdiction kind differs from government level; DF is not a municipality')


def synchronize(connection, capture, registry):
    """Validate then commit exact evidence, current rows and one successful receipt."""
    if not isinstance(connection, psycopg.Connection):
        raise ValueError('PostgreSQL connection required')
    snapshot = normalize(capture, registry)
    with connection.transaction():
        identity = connection.execute("SELECT current_database(), current_user, current_setting('server_version_num')::int").fetchone()
        if identity[:2] != ('dentro_iaia', 'dentro_iaia_app') or not 160000 <= identity[2] < 170000:
            raise ValueError('iaia PostgreSQL 16 application identity required')
        connection.execute('SELECT pg_advisory_xact_lock(1313012)')
        existing = {row[0]: tuple(row[1:]) for row in connection.execute('''SELECT institution_id,
            name,government_level,power,institution_type,autonomy,administration,jurisdiction_id,
            jurisdiction_basis,provenance_kind,discovery_status,evidence FROM public.dentro_iaia_institution''').fetchall()}
        incoming = {row['institution_id'] for row in snapshot['records']}
        if set(existing) - incoming:
            raise ValueError('Existing institution omitted; source withdrawal needs explicit reconciliation')
        changed = [row for row in snapshot['records'] if existing.get(row['institution_id']) != tuple(row[key] for key in FIELDS)]
        latest = connection.execute('SELECT max(last_retrieved_at) FROM public.dentro_iaia_institution_check').fetchone()[0]
        if changed and latest is not None and snapshot['first_retrieved_at'] <= latest:
            raise ValueError('Stale or overlapping material institution cohort')
        jurisdictions(connection, snapshot['records'])
        provenance(connection, snapshot)
        for row in changed:
            write_record(connection, row, snapshot['snapshot_digest'])
        connection.execute('''INSERT INTO public.dentro_iaia_institution_check
            (snapshot_digest,source_observations,first_retrieved_at,last_retrieved_at) VALUES (%s,%s,%s,%s)''',
            (snapshot['snapshot_digest'], Jsonb(snapshot['metadata']), snapshot['first_retrieved_at'], snapshot['last_retrieved_at']))
    return {'snapshot_digest': snapshot['snapshot_digest'], 'records': len(incoming), 'inserted': len(incoming - set(existing)),
            'changed': len(changed), 'documents': len(snapshot['documents']),
            'site_owner_candidates': sum(row['discovery_status'] == 'site_owner_candidate' for row in snapshot['records'])}


def provenance(connection, snapshot):
    for document in snapshot['documents'].values():
        connection.execute('''INSERT INTO public.dentro_iaia_institution_document(document_digest,raw_body)
            VALUES (%s,%s) ON CONFLICT (document_digest) DO NOTHING''', (document['metadata']['sha256'], document['raw']))
    connection.execute('''INSERT INTO public.dentro_iaia_institution_snapshot
        (snapshot_digest,registry,source_documents,first_retrieved_at,last_retrieved_at)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT (snapshot_digest) DO NOTHING''',
        (snapshot['snapshot_digest'], Jsonb(snapshot['registry']), Jsonb(snapshot['metadata']),
         snapshot['first_retrieved_at'], snapshot['last_retrieved_at']))


def write_record(connection, row, snapshot_digest):
    connection.execute('''INSERT INTO public.dentro_iaia_institution
        (institution_id,provider,native_id,name,government_level,power,institution_type,autonomy,administration,
         jurisdiction_id,jurisdiction_basis,provenance_kind,discovery_status,evidence,first_snapshot,last_snapshot)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (institution_id) DO UPDATE SET name=EXCLUDED.name,government_level=EXCLUDED.government_level,
          power=EXCLUDED.power,institution_type=EXCLUDED.institution_type,autonomy=EXCLUDED.autonomy,
          administration=EXCLUDED.administration,jurisdiction_id=EXCLUDED.jurisdiction_id,
          jurisdiction_basis=EXCLUDED.jurisdiction_basis,
          provenance_kind=EXCLUDED.provenance_kind,discovery_status=EXCLUDED.discovery_status,
          evidence=EXCLUDED.evidence,last_snapshot=EXCLUDED.last_snapshot''',
        (row['institution_id'],row['provider'],row['native_id'],*(row[key] for key in FIELDS[:-1]),
         Jsonb(row['evidence']),snapshot_digest,snapshot_digest))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    args = parser.parse_args()
    try:
        capture, registry = load(args.snapshot)
        with connect() as connection:
            result = synchronize(connection, capture, registry)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, psycopg.Error):
        print('Institution sync failed: source, configuration or PostgreSQL operation rejected', file=sys.stderr)
        return 1
    print('PASS: institution seeds synchronized ' + json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
