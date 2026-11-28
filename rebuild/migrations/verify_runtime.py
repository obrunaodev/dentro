#!/usr/bin/env python3
"""Exercise real PG16 migration behavior without deleting fixtures or tables."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

import psycopg
from psycopg import sql
from rebuild.migrations import migrate


def snapshot(connection):
    tables = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall()
    return {name: sorted(repr(row) for row in connection.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier('public', name))).fetchall()) for (name,) in tables}


def cli(namespace, directory=None, environment=None):
    command = [sys.executable, str(migrate.ROOT / 'migrate.py'), '--namespace', namespace]
    if directory is not None:
        command.extend(['--directory', str(directory)])
    return subprocess.run(command, env=environment, capture_output=True, text=True, timeout=15)


def rejected(namespace, files, label):
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        for name, body in files.items():
            (directory / name).write_text(body)
        result = cli(namespace, directory)
    assert result.returncode != 0, label
    assert 'Migration failed:' in result.stderr, label
    print('PASS: ' + label)


def concurrency(connect, namespace):
    lock = 1313001 if namespace == 'app' else 1313002
    result = []
    migrations = migrate.load_migrations(migrate.ROOT / namespace)
    def caller():
        with connect() as connection:
            connection.execute("SET application_name = 'dentro-rebuild-b13'")
            result.append(migrate.apply(connection, namespace, migrations))
    with connect() as holder:
        holder.execute('BEGIN')
        holder.execute('SELECT pg_advisory_xact_lock(%s)', (lock,))
        threads = [threading.Thread(target=caller) for _ in range(2)]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            holder.execute('SELECT pg_stat_clear_snapshot()')
            waiting = holder.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name='dentro-rebuild-b13' AND wait_event='advisory'").fetchone()[0]
            if waiting == 2:
                break
            time.sleep(0.025)
        assert waiting == 2, 'Both callers must actually wait on the migration lock'
        holder.execute('COMMIT')
        for thread in threads:
            thread.join(timeout=10)
        assert result == [0, 0]
    print('PASS: two concurrent migration callers wait and serialize without ledger changes')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--namespace', choices=migrate.IDENTITIES, required=True)
    args = parser.parse_args()
    namespace = args.namespace
    settings, password = migrate.configuration(namespace)
    def connect():
        return psycopg.connect(**settings, password=password, connect_timeout=2, autocommit=True,
                              options='-c statement_timeout=5000 -c lock_timeout=3000')
    with connect() as connection:
        connection.execute('CREATE TABLE IF NOT EXISTS public.b13_user_reference_fixture (owner_id text PRIMARY KEY, reference text NOT NULL, bytes bytea NOT NULL)')
        connection.execute("INSERT INTO public.b13_user_reference_fixture VALUES ('b13-owner', 'preserved-private-citation', decode('000102ff','hex')) ON CONFLICT DO NOTHING")
        before = snapshot(connection)
        for _ in range(2):
            result = cli(namespace)
            assert result.returncode == 0, 'Normal migration CLI failed'
            print(result.stdout.strip())
        after = snapshot(connection)
        assert all(after.get(name) == rows for name, rows in before.items())
        print('PASS: all existing public fixture and private-reference rows unchanged')
        manifest = {path.name: path.read_text() for path in (migrate.ROOT / namespace).iterdir()}
        pending = len(manifest) + 1
        rejected(namespace, {**manifest, f'{pending:04d}_atomic_probe.sql': 'CREATE TABLE public.b13_failed_atomicity (id integer)', f'{pending + 1:04d}_fail.sql': 'SELECT 1 / 0'}, 'failed pending batch rolls back prior DDL and ledger inserts')
        assert connection.execute("SELECT to_regclass('public.b13_failed_atomicity')").fetchone()[0] is None
        name = next(iter(manifest))
        rejected(namespace, {name: manifest[name] + '\n-- drift\n'}, 'changed applied checksum rejected')
        rejected(namespace, {'0001_renamed.sql': manifest[name]}, 'changed applied filename rejected')
        rejected(namespace, {**manifest, f'{pending + 1:04d}_gap.sql': 'SELECT 1'}, 'missing pending version rejected')
        rejected(namespace, {**manifest, f'{pending:04d}_commit.sql': 'COMMIT'}, 'explicit transaction control rejected')
        rejected(namespace, {**manifest, f'{pending:04d}_escape.sql': 'SELECT 1; COMMIT; CREATE TABLE public.b13_escape (id int)'}, 'multiple-statement transaction escape rejected by PostgreSQL')
        assert connection.execute("SELECT to_regclass('public.b13_escape')").fetchone()[0] is None
        assert snapshot(connection) == after
        concurrency(connect, namespace)
        assert snapshot(connection) == after
        import os
        environment = dict(os.environ)
        environment.pop('DATABASE_DSN')
        result = cli(namespace, environment=environment)
        assert result.returncode != 0 and 'Migration failed:' in result.stderr
        print('PASS: missing PostgreSQL DSN fails without database fallback')
        digest = hashlib.sha256(repr(sorted(after.items())).encode()).hexdigest()
        print(f'PASS: {namespace} retained row snapshot SHA-256 {digest}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
