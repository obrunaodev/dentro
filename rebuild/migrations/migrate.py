#!/usr/bin/env python3
"""Apply checksum-pinned PostgreSQL migrations for one rebuild authority."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import sys

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

IDENTITIES = {'app': ('vps', 'dentro_app'), 'iaia': ('iaia', 'dentro_iaia')}
ROOT = Path(__file__).resolve().parent


def configuration(namespace):
    """Read only this invocation's bounded PostgreSQL identity and secret file."""
    if namespace not in IDENTITIES:
        raise ValueError('Unknown migration namespace')
    dsn = os.environ.get('DATABASE_DSN')
    secret = os.environ.get('DATABASE_PASSWORD_FILE')
    if not dsn or not secret:
        raise ValueError('PostgreSQL configuration is required')
    settings = conninfo_to_dict(dsn)
    side, _ = IDENTITIES[namespace]
    if (set(settings) != {'host', 'port', 'dbname', 'user'}
            or settings['dbname'] != f'dentro_{side}'
            or settings['user'] != f'dentro_{side}_app'
            or settings['port'] != '5432'
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', settings['host'])):
        raise ValueError('Invalid PostgreSQL migration identity')
    password = Path(secret).read_text().strip()
    if not re.fullmatch(r'[a-f0-9]{64}', password):
        raise ValueError('Invalid PostgreSQL migration secret')
    return settings, password


def load_migrations(directory):
    """Validate immutable numbered SQL inputs before opening a database."""
    if not isinstance(directory, Path) or not directory.is_dir():
        raise ValueError('Migration directory is required')
    migrations = []
    versions = set()
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix != '.sql':
            raise ValueError('Unexpected migration input')
        match = re.fullmatch(r'([0-9]{4})_([a-z][a-z0-9_]*)\.sql', path.name)
        if not match or int(match[1]) == 0 or int(match[1]) in versions:
            raise ValueError('Invalid or duplicate migration version')
        version = int(match[1])
        versions.add(version)
        body = path.read_bytes()
        statement = body.decode('utf-8')
        # A reviewed migration is one transactional SQL statement, never a script.
        command = re.sub(r'(?m)^\s*--[^\n]*(?:\n|$)', '', statement).lstrip()
        if not re.match(r'(CREATE|ALTER|COMMENT|INSERT|UPDATE|DELETE|SELECT)\b', command, re.I):
            raise ValueError('Unsupported migration statement')
        migrations.append((version, path.name, hashlib.sha256(body).hexdigest(), statement))
    if not migrations or [row[0] for row in migrations] != list(range(1, len(migrations) + 1)):
        raise ValueError('Contiguous migration versions starting at 0001 are required')
    return migrations


def apply(connection, namespace, migrations):
    """Serialize and atomically apply one authority's complete pending batch."""
    if namespace not in IDENTITIES or not migrations:
        raise ValueError('Namespace and migrations are required')
    side, prefix = IDENTITIES[namespace]
    ledger = sql.Identifier('public', prefix + '_schema_migrations')
    # Transaction-scoped lock also protects first creation of the ledger itself.
    lock = 1313001 if namespace == 'app' else 1313002
    with connection.transaction():
        connection.execute("SET LOCAL statement_timeout = '5s'")
        connection.execute("SET LOCAL lock_timeout = '3s'")
        connection.execute("SET LOCAL idle_in_transaction_session_timeout = '10s'")
        identity = connection.execute('SELECT current_database(), current_user, current_setting(\'server_version_num\')::int').fetchone()
        if identity[:2] != (f'dentro_{side}', f'dentro_{side}_app') or not 160000 <= identity[2] < 170000:
            raise ValueError('PostgreSQL 16 application identity is required')
        connection.execute('SELECT pg_advisory_xact_lock(%s)', (lock,))
        connection.execute(sql.SQL("""
            CREATE TABLE IF NOT EXISTS {} (
                version integer PRIMARY KEY CHECK (version > 0),
                name text NOT NULL UNIQUE,
                checksum text NOT NULL CHECK (checksum ~ '^[a-f0-9]{{64}}$'),
                applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
            )
        """).format(ledger))
        applied = connection.execute(sql.SQL('SELECT version, name, checksum FROM {} ORDER BY version').format(ledger)).fetchall()
        expected = [migration[:3] for migration in migrations]
        if applied != expected[:len(applied)]:
            raise ValueError('Migration history conflicts with immutable inputs')
        for version, name, checksum, statement in migrations[len(applied):]:
            connection.execute(statement, prepare=True)
            connection.execute(sql.SQL('INSERT INTO {} (version, name, checksum) VALUES (%s, %s, %s)').format(ledger), (version, name, checksum))
    return len(migrations) - len(applied)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--namespace', choices=IDENTITIES, required=True)
    parser.add_argument('--directory', type=Path, help='Reviewed migration manifest directory')
    args = parser.parse_args()
    try:
        migrations = load_migrations(args.directory if args.directory is not None else ROOT / args.namespace)
        settings, password = configuration(args.namespace)
        with psycopg.connect(**settings, password=password, connect_timeout=2,
                             autocommit=True, application_name='dentro-rebuild-b13',
                             options='-c statement_timeout=5000 -c lock_timeout=3000') as connection:
            count = apply(connection, args.namespace, migrations)
    except (OSError, UnicodeError, ValueError, psycopg.Error):
        print('Migration failed: configuration, history or PostgreSQL operation rejected', file=sys.stderr)
        return 1
    print(f'PASS: {args.namespace} migrations applied={count} total={len(migrations)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
