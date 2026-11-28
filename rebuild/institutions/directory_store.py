"""Commit independent directory observations to the isolated iaia PostgreSQL authority."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

import psycopg
from psycopg.types.json import Jsonb

from rebuild.institutions.directory_capture import policies, read_packet, unpack
from rebuild.institutions.directory_html import ListingError, enumerate_listing
from rebuild.institutions.directory_siorg import LAYOUT as SIORG_LAYOUT, enumerate_siorg
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import connect


def interpret(packet, policy):
    """Separate corrupt replay inputs from authenticatable bytes with an unresolved layout."""
    raw, metadata = unpack(packet, policy)
    if raw is None:
        issue = 'Capture process exceeded its 45-second deadline' if packet['outcome']=='capture_timeout' else 'Origin unavailable under bounded HTTPS policy'
        return raw, metadata, [], issue
    siorg = policy['layout'] == SIORG_LAYOUT
    expected = 'application/json' if siorg else 'text/html'
    if metadata['content_type'].split(';')[0].strip().lower() != expected:
        return raw, metadata, [], 'Expected a source JSON document' if siorg else 'Expected a source HTML document'
    try:
        rows = enumerate_siorg(raw, policy) if siorg else enumerate_listing(raw.decode('utf-8'), policy)
    except UnicodeDecodeError:
        return raw, metadata, [], 'Invalid UTF-8 source page'
    except ListingError as error:
        return raw, metadata, [], str(error)
    return raw, metadata, rows, None


def add_revision(connection, policy, revision, rows):
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_directory_revision
        (revision,scope_key,geography_id,policy) VALUES (%s,%s,%s,%s)
        ON CONFLICT (revision) DO NOTHING RETURNING revision''',
        (revision, policy['key'], policy['territory'], Jsonb(policy))).fetchone()
    if inserted:
        with connection.cursor() as cursor:
            cursor.executemany('''INSERT INTO public.dentro_iaia_directory_member
                (revision,institution_id,native_id,name,source_group,families) VALUES (%s,%s,%s,%s,%s,%s)''',
                [(revision,r['institution_id'],r['native_id'],r['name'],r['source_group'],r['families']) for r in rows])
    return bool(inserted)


def reconcile(connection, packet, policy):
    """Store one scoped attempt and keep previously observed versions immutable."""
    if not isinstance(connection, psycopg.Connection):
        raise ValueError('An iaia PostgreSQL connection is required')
    raw, metadata, rows, issue = interpret(packet, policy)
    scope = policy['key']
    revision = None if issue else digest(canonical({'policy': policy, 'rows': rows}))
    outcome = 'unresolved' if issue else 'observed'
    with connection.transaction():
        current = connection.execute("SELECT current_database(),current_user,current_setting('server_version_num')::int").fetchone()
        if current[:2] != ('dentro_iaia','dentro_iaia_app') or not 160000 <= current[2] < 170000:
            raise ValueError('Isolated iaia PostgreSQL 16 application role required')
        connection.execute('SELECT pg_advisory_xact_lock(1313013,hashtext(%s))', (scope,))
        last = connection.execute('''SELECT revision FROM public.dentro_iaia_directory_check
            WHERE scope_key=%s AND outcome='observed' ORDER BY retrieved_at DESC,check_id DESC LIMIT 1''', (scope,)).fetchone()
        changed = revision is not None and (not last or last[0] != revision)
        if changed:
            latest = connection.execute('SELECT max(retrieved_at) FROM public.dentro_iaia_directory_check WHERE scope_key=%s', (scope,)).fetchone()[0]
            if latest is not None and datetime.fromisoformat(packet['started_at']) <= latest:
                raise ValueError('Stale or overlapping changed directory scope')
        if policy['territory'] is not None:
            geo = connection.execute('SELECT kind FROM public.dentro_iaia_geography WHERE geography_id=%s', (policy['territory'],)).fetchone()
            if geo != (policy['territory_kind'],):
                raise ValueError('Reviewed directory territory is missing or has different kind')
        if raw is not None:
            connection.execute('''INSERT INTO public.dentro_iaia_institution_document(document_digest,raw_body)
                VALUES (%s,%s) ON CONFLICT (document_digest) DO NOTHING''', (metadata['sha256'],raw))
        created = add_revision(connection, policy, revision, rows) if changed else False
        receipt = connection.execute('''INSERT INTO public.dentro_iaia_directory_check
            (scope_key,revision,document_digest,policy_digest,metadata,started_at,retrieved_at,outcome,issue)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING check_id''',
            (scope,revision,metadata.get('sha256'),packet['policy_digest'],Jsonb(metadata),
             packet['started_at'],packet['retrieved_at'],outcome,issue)).fetchone()[0]
    return {'scope_key':scope,'check_id':receipt,'outcome':outcome,'issue':issue,'members':len(rows),
            'material_changed':changed,'revision_created':created,'revision':revision,
            'document_digest':metadata.get('sha256')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    rules = policies()
    parser.add_argument('--scope', choices=rules)
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--report', action='store_true')
    parser.add_argument('--members', action='store_true')
    parser.add_argument('--history', type=int, default=0)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    try:
        with connect() as conn:
            conn.execute("SET application_name = 'dentro-rebuild-c13'")
            if args.verify:
                from rebuild.institutions.verify_directories import verify
                verify(conn)
                return 0
            if args.report:
                from rebuild.institutions.directory_report import report
                with conn.transaction():
                    conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                    result = [report(conn,p,args.members,args.history) for p in rules.values() if not args.scope or p['key']==args.scope]
            else:
                packet = read_packet(args.snapshot)
                result = reconcile(conn, packet, rules[args.scope])
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, psycopg.Error) as error:
        print('Directory operation rejected:', type(error).__name__, file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, default=str))
    return 0 if args.report or result['outcome'] == 'observed' else 2


if __name__ == '__main__':
    sys.exit(main())
