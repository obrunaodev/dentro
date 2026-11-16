"""Read each protected original-column table once on the qualified ST17 candidate."""
import hashlib
import json
import os
from pathlib import Path
import signal
import time

ROOT = Path('/work')
ST16 = Path('/st16')
EXPECTED = '7703332848834527266'
SCHEMA = 'c37cc9aca58ef311940a87dd61dacb53a11df789b6d4c03d4d1f2e9092e9aac5'
PRIORITY = ('worker_jobs', 'source_runs', 'collection_manifests', 'collection_resources',
            'contest_candidates', 'linked_resource_origins', 'source_linked_offsets')


def load(path):
    data = path.read_bytes()
    return json.loads(data), hashlib.sha256(data).hexdigest()


def ordered_tables(tables):
    return sorted(tables, key=lambda name: (0, PRIORITY.index(name)) if name in PRIORITY else (1, name))


def fingerprint(db, query):
    count = total = xor = 0
    with db.cursor().copy(query) as copy:
        for row in copy:
            value = int.from_bytes(hashlib.sha256(row).digest(), 'big')
            count += 1
            total = (total + value) % (1 << 256)
            xor ^= value
    return {'rows': count, 'sha256_sum_mod_2_256': f'{total:064x}', 'sha256_xor': f'{xor:064x}'}


def save(out, state):
    temporary = out / 'checkpoint.tmp'
    with temporary.open('w') as stream:
        json.dump(state, stream, sort_keys=True, indent=2)
        stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
    os.replace(temporary, out / 'checkpoint.json')


def fixture_error(fixture, plan, run):
    if (type(fixture.get('run_id')) is not int or type(fixture.get('observation_id')) is not int
            or fixture['observation_id'] <= plan['ceiling']
            or fixture.get('source_id') != 'st17-isolated-concurrency-fixture'
            or run != (fixture['run_id'], fixture['source_id'], 'partial', {'st17_isolated_fixture': True})):
        return 'The single excluded fixture run is not verified'
    return None


def expired(signum, frame):
    raise TimeoutError('Protected-table collector deadline reached')


def main():
    import psycopg
    from psycopg import sql
    deadline = float(os.environ['ST17_VERIFY_DEADLINE'])
    if time.time() >= deadline - 30:
        raise TimeoutError('Insufficient collector time')
    dsn = os.environ['ST17_DATABASE_URL']
    params = psycopg.conninfo.conninfo_to_dict(dsn)
    if params.get('host') != '/socket' or params.get('dbname') != 'dentro':
        raise ValueError('Private candidate socket/database required')
    before, before_sha = load(ST16 / 'full-baseline-20261115T2232/checkpoint.json')
    metadata, metadata_sha = load(ST16 / 'metadata-before.json')
    fixture, fixture_sha = load(ROOT / 'fixture.json')
    plan, plan_sha = load(ROOT / 'plan.json')
    bindings = {'before_sha256': before_sha, 'metadata_sha256': metadata_sha,
        'fixture_sha256': fixture_sha, 'plan_sha256': plan_sha,
        'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    out = ROOT / 'protected-tables-final'
    if out.exists():
        state, _ = load(out / 'checkpoint.json')
        if any(state.get(key) != value for key, value in bindings.items()):
            raise ValueError('Protected collector checkpoint binding differs')
    else:
        out.mkdir()
        state = {'complete': False, 'system_identifier': EXPECTED,
            'manifest_sha256': before['manifest_sha256'], **bindings, 'tables': {}, 'errors': []}
        save(out, state)
    selected = set(before['tables']) - {'source_observations', 'application_schema_state'}
    if len(selected) != 170:
        raise ValueError('Expected exact 170 protected tables')
    url = psycopg.conninfo.make_conninfo(dsn,
        options='-c default_transaction_read_only=on -c lock_timeout=3000', connect_timeout='5')
    signal.signal(signal.SIGALRM, expired)
    signal.alarm(max(1, int(deadline - time.time())))
    try:
        with psycopg.connect(url, autocommit=True) as db:
            db.execute("SET statement_timeout='5s'")
            identity = db.execute("SELECT system_identifier::text,current_database(),inet_server_addr(),current_setting('data_directory') FROM pg_control_system()").fetchone()
            if identity != (EXPECTED, 'dentro', None, '/var/lib/postgresql/data'):
                raise ValueError('Unexpected candidate')
            schema = db.execute('SELECT max(version),(SELECT fingerprint FROM application_schema_state WHERE id=1) FROM ingestion_schema_versions').fetchone()
            if schema != (67, SCHEMA):
                raise ValueError('Qualified schema67 required')
            run = db.execute('SELECT id,source_id,status,result::jsonb FROM source_runs WHERE id=%s', (fixture['run_id'],)).fetchone()
            error = fixture_error(fixture, plan, run)
            if error:
                raise ValueError(error)
            for name in ordered_tables(selected):
                if name in state['tables']:
                    continue
                if time.time() >= deadline - 30:
                    break
                db.execute("SELECT set_config('statement_timeout',%s,false)", (str(max(1, int((deadline - time.time() - 15) * 1000))),))
                projection = sql.SQL(',').join(sql.Identifier(c) for c in before['tables'][name]['columns'])
                where = sql.SQL('')
                if name == 'source_runs':
                    where = sql.SQL(' WHERE id <> {}').format(sql.Literal(fixture['run_id']))
                elif name == 'ingestion_schema_versions':
                    where = sql.SQL(' WHERE version = ANY({})').format(sql.Literal([row[0] for row in metadata['schema_versions']]))
                query = sql.SQL('COPY (SELECT row_to_json(t)::text FROM (SELECT {} FROM {}{}) t) TO STDOUT').format(projection, sql.Identifier('public', name), where)
                actual = fingerprint(db, query)
                state['tables'][name] = {'matches': actual == before['tables'][name]['fingerprint'], 'fingerprint': actual}
                save(out, state)
                print(json.dumps({'table': name, 'matches': state['tables'][name]['matches'], 'rows': actual['rows']}), flush=True)
    except Exception as exc:
        state['errors'].append({'type': type(exc).__name__, 'message': str(exc)})
        save(out, state)
        raise
    finally:
        signal.alarm(0)
    state['complete'] = set(state['tables']) == selected and all(row['matches'] for row in state['tables'].values()) and not state['errors']
    save(out, state)
    print(json.dumps({'complete': state['complete'], 'tables': len(state['tables'])}), flush=True)
    if not state['complete']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
