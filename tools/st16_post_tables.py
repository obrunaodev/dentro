"""Checkpoint original-column table comparisons after an isolated schema upgrade."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import time

from psycopg import sql

spec = importlib.util.spec_from_file_location('baseline', Path(__file__).with_name('st16_full_baseline.py'))
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)
baseline.DEADLINE = float(os.environ['ST16_INSPECT_DEADLINE'])
ROOT = Path('/task')
OUT = ROOT / 'post-schema-tables'
EXPECTED_FINGERPRINT = 'c37cc9aca58ef311940a87dd61dacb53a11df789b6d4c03d4d1f2e9092e9aac5'
PRIORITY = ('worker_jobs', 'source_runs', 'collection_manifests', 'collection_resources',
            'contest_candidates', 'linked_resource_origins', 'source_linked_offsets')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(state):
    tmp = OUT / 'checkpoint.tmp'
    with tmp.open('w') as f:
        json.dump(state, f, sort_keys=True, indent=2)
        f.write('\n')
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, OUT / 'checkpoint.json')
    fd = os.open(OUT, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def ordered_tables(tables):
    return sorted(tables, key=lambda name: (0 if name in PRIORITY else 1, PRIORITY.index(name) if name in PRIORITY else name))


def metadata(db, before, old_metadata):
    versions = db.execute('SELECT version,description FROM ingestion_schema_versions ORDER BY version').fetchall()
    old_versions = [tuple(row) for row in old_metadata['schema_versions']]
    from app.postgres import schema_contract
    contract = schema_contract()
    actual_versions = {row[0] for row in versions}
    expected_versions = set(contract['versions']) | {row[0] for row in old_versions}
    state = db.execute('SELECT id,fingerprint FROM application_schema_state ORDER BY id').fetchall()
    seqs = {}
    for name in old_metadata['sequences']:
        schema, table = name.split('.', 1)
        seqs[name] = list(db.execute(sql.SQL('SELECT last_value,is_called FROM {}').format(sql.Identifier(schema, table))).fetchone())
    sequence_names = {row[0] for row in db.execute("SELECT n.nspname||'.'||c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='S' AND n.nspname='public'")}
    old_catalog = json.loads((ROOT / 'resume-catalog-before.json').read_text())
    current = db.execute((ROOT / 'st16_catalog_before.sql').read_text()).fetchone()[0]
    old_tables = set(before['tables'])
    current_tables = {row[0] for row in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
    new_tables = sorted(current_tables - old_tables)
    counts = {name: db.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier('public', name))).fetchone()[0] for name in new_tables}
    return {
        'old_versions_preserved': all(row in versions for row in old_versions),
        'version_set_matches': actual_versions == expected_versions,
        'schema_state_matches': state == [(1, EXPECTED_FINGERPRINT)] and contract['fingerprint'] == EXPECTED_FINGERPRINT,
        'sequences_match': seqs == old_metadata['sequences'] and sequence_names == set(old_metadata['sequences']),
        'witness_matches': list(db.execute('SELECT id,run_id,octet_length(payload),md5(payload) FROM source_observations WHERE id=69659').fetchone()) == old_metadata['witness_69659'],
        'old_columns_preserved': all(item in current['columns'] for item in old_catalog['columns']),
        'old_triggers_preserved': all(item in current['triggers'] for item in old_catalog['triggers']),
        'old_functions_changed': [item[0] for item in old_catalog['functions'] if item not in current['functions']],
        'old_table_acls_changed': [item[0] for item in old_catalog['table_acl'] if item not in current['table_acl']],
        'new_tables': new_tables, 'removed_tables': sorted(old_tables - current_tables), 'new_table_rows': counts,
        'storage_control': list(db.execute('SELECT mode,revision,write_policy_id FROM observation_storage_control WHERE id=1').fetchone()),
    }


def main():
    schema_path = ROOT / 'resume-schema-result.json'
    before_path = ROOT / 'full-baseline-20261115T2232/checkpoint.json'
    result = json.loads(schema_path.read_text())
    before = json.loads(before_path.read_text())
    old_metadata = json.loads((ROOT / 'metadata-before.json').read_text())
    if not result['committed'] or result['manifest_sha256'] != before['manifest_sha256']:
        raise ValueError('Committed candidate schema proof required')
    bindings = {'schema_result_sha256': sha(schema_path), 'before_sha256': sha(before_path),
                'metadata_before_sha256': sha(ROOT / 'metadata-before.json'),
                'catalog_before_sha256': sha(ROOT / 'resume-catalog-before.json'),
                'catalog_query_sha256': sha(ROOT / 'st16_catalog_before.sql')}
    if OUT.exists():
        state = json.loads((OUT / 'checkpoint.json').read_text())
        if any(state.get(key) != value for key, value in bindings.items()) or state.get('script_sha256') != sha(Path(__file__)):
            raise ValueError('Existing post-schema checkpoint identity mismatch')
    else:
        OUT.mkdir()
        state = {'complete': False, 'tables_complete': False, 'system_identifier': result['system_identifier'],
                 'manifest_sha256': result['manifest_sha256'], **bindings, 'script_sha256': sha(Path(__file__)),
                 'tables': {}, 'metadata': {}, 'pending_manual_catalog_review': True}
        save(state)
    with baseline.connect() as db:
        identity = db.execute("SELECT system_identifier::text,current_database(),inet_server_addr(),current_setting('data_directory') FROM pg_control_system()").fetchone()
        if identity != (result['system_identifier'], 'dentro', None, '/var/lib/postgresql/data'):
            raise ValueError('Unexpected candidate')
        observed = metadata(db, before, old_metadata)
        if state['metadata'] and state['metadata'] != observed:
            raise ValueError('Post-schema metadata changed between scans')
        state['metadata'] = observed
        save(state)
        selected = set(before['tables']) - {'source_observations', 'application_schema_state'}
        for name in ordered_tables(selected):
            if name in state['tables']:
                continue
            if time.time() >= baseline.DEADLINE - 30:
                break
            entry = before['tables'][name]
            projection = sql.SQL(',').join(sql.Identifier(c) for c in entry['columns'])
            where = sql.SQL(' WHERE version = ANY({})').format(sql.Literal([row[0] for row in old_metadata['schema_versions']])) if name == 'ingestion_schema_versions' else sql.SQL('')
            query = sql.SQL('COPY (SELECT row_to_json(t)::text FROM (SELECT {} FROM {}{}) t) TO STDOUT').format(projection, sql.Identifier('public', name), where)
            fingerprint = baseline.fingerprint(db, query)
            state['tables'][name] = {'matches': fingerprint == entry['fingerprint'], 'rows': fingerprint['rows']}
            save(state)
            print(json.dumps({'table': name, 'matches': state['tables'][name]['matches']}), flush=True)
        if 'worker_job_nonnull_epoch' not in state and time.time() < baseline.DEADLINE - 30:
            state['worker_job_nonnull_epoch'] = db.execute('SELECT count(*) FROM worker_jobs WHERE observation_operation_epoch IS NOT NULL').fetchone()[0]
            save(state)
    state['tables_complete'] = set(state['tables']) == selected and all(item['matches'] for item in state['tables'].values())
    save(state)
    print(json.dumps({'complete': False, 'tables_complete': state['tables_complete'], 'tables_checked': len(state['tables'])}), flush=True)


if __name__ == '__main__':
    main()
