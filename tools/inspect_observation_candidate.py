"""Capture bounded read-only identities on the explicitly selected ST16 clone."""
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time

import psycopg
from psycopg import sql

ROOT = Path('/task')
DSN = os.environ['ST16_DATABASE_URL']
DEADLINE = float(os.environ['ST16_INSPECT_DEADLINE'])
EXPECTED = '7703332848834527266'
REFERENCE_TABLES = {
    'source_document_references', 'opportunity_evidence', 'opportunity_aliases', 'workspace_publications',
    'discovery_record_observations', 'linked_resource_origins', 'extraction_scan',
    'worker_jobs', 'source_runs', 'opportunities', 'opportunity_versions',
    'source_document_versions', 'source_document_changes', 'source_document_retries',
    'source_linked_offsets', 'document_origins', 'resource_versions', 'saved',
    'contest_candidates', 'collection_manifests', 'collection_resources',
}
REFERENCE_COLUMNS = {'observation_id','origin_observation_id','run_id','first_seen_run',
    'last_seen_run','updated_run_id','origin_key','user_id','owner_id'}


def expire(signum, frame):
    raise TimeoutError('ST16 inspection deadline reached; completed evidence remains')


def save(path, result):
    temporary = path.with_suffix('.pending')
    temporary.write_text(json.dumps(result, sort_keys=True, indent=2, default=str) + '\n')
    os.replace(temporary, path)


def check_target(db):
    params = psycopg.conninfo.conninfo_to_dict(DSN)
    if params.get('host') != '/socket' or params.get('dbname') != 'dentro':
        raise ValueError('ST16 inspection requires its private socket and database')
    manifest = ROOT / 'clone-manifest.jsonl'
    if not manifest.exists() or json.loads(manifest.read_text().splitlines()[-1]).get('type') != 'complete':
        raise ValueError('A complete verified clone manifest is required')
    inventory = json.loads((ROOT / 'clone-inventory.json').read_text())
    if not inventory.get('complete') or inventory.get('manifest_sha256') != hashlib.sha256(manifest.read_bytes()).hexdigest():
        raise ValueError('Verified clone inventory does not match the manifest')
    identity = db.execute('SELECT system_identifier::text,current_database(),inet_server_addr(),current_setting(\'data_directory\') FROM pg_control_system()').fetchone()
    if identity != (EXPECTED, 'dentro', None, '/var/lib/postgresql/data'):
        raise ValueError('Unexpected candidate database identity')


def table_fingerprint(db, table):
    count = total = xor = 0
    with db.transaction():
        with db.cursor(name='st16_reference_scan') as cursor:
            cursor.itersize = 16
            cursor.execute(sql.SQL('SELECT row_to_json(t)::text FROM {} t').format(sql.Identifier('public', table)))
            for (value,) in cursor:
                digest = int.from_bytes(hashlib.sha256(value.encode()).digest(), 'big')
                count += 1
                total = (total + digest) % (1 << 256)
                xor ^= digest
    return {'rows':count,'sha256_sum_mod_2_256':f'{total:064x}','sha256_xor':f'{xor:064x}'}


def run(phase):
    if phase not in ('before','after'):
        raise ValueError('Expected before or after')
    metadata_only = os.environ.get('ST16_METADATA_ONLY') == '1'
    private_only = os.environ.get('ST16_PRIVATE_ONLY') == '1'
    small_only = os.environ.get('ST16_SMALL_REFERENCES_ONLY') == '1'
    if sum((metadata_only,private_only,small_only)) > 1:
        raise ValueError('Choose a single inspection scope')
    output = ROOT / (('metadata-' if metadata_only else 'private-' if private_only else 'small-references-' if small_only else 'inspection-') + phase + '.json')
    result = {'phase':phase, 'complete':False, 'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'started_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'table_counts':{}, 'references':{}, 'private_state':{}}
    if time.time() >= DEADLINE:
        raise TimeoutError('ST16 inspection deadline already elapsed')
    signal.signal(signal.SIGALRM, expire)
    signal.alarm(max(1, int(DEADLINE - time.time())))
    url = psycopg.conninfo.make_conninfo(DSN, options='-c default_transaction_read_only=on -c statement_timeout=300000')
    with psycopg.connect(url, autocommit=True) as db:
        check_target(db)
        result['system_identifier'] = EXPECTED
        result['manifest_sha256'] = hashlib.sha256((ROOT/'clone-manifest.jsonl').read_bytes()).hexdigest()
        result['server_version'] = db.execute('SHOW server_version').fetchone()[0]
        result['checksums'] = db.execute('SHOW data_checksums').fetchone()[0]
        result['schema_versions'] = db.execute('SELECT * FROM ingestion_schema_versions ORDER BY version').fetchall()
        tables = [r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")]
        result['tables'] = tables
        defs = db.execute("""SELECT c.table_name,c.column_name FROM information_schema.columns c
            JOIN pg_class t ON t.relname=c.table_name JOIN pg_namespace n ON n.oid=t.relnamespace
            WHERE c.table_schema='public' AND n.nspname='public' AND t.relkind IN ('r','p')
            ORDER BY c.table_name,c.ordinal_position""").fetchall()
        selected = REFERENCE_TABLES | {table for table, column in defs if column in REFERENCE_COLUMNS}
        selected |= {table for table in tables if 'migration' in table or 'retirement' in table or 'continuity' in table}
        selected.discard('source_observations')
        result['reference_tables_absent'] = sorted(REFERENCE_TABLES - set(tables))
        result['reference_tables_selected'] = sorted(selected & set(tables))
        result['sequences'] = {}
        for schema, name in db.execute("SELECT n.nspname,c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='S' AND n.nspname='public' ORDER BY 1,2"):
            result['sequences'][schema+'.'+name] = db.execute(sql.SQL('SELECT last_value,is_called FROM {}').format(sql.Identifier(schema,name))).fetchone()
        result['witness_69659'] = db.execute('SELECT id,run_id,octet_length(payload),md5(payload) FROM source_observations WHERE id=69659').fetchone()
        result['catalog_digest'] = {}
        result['catalog'] = {}
        for label, query in {
            'constraints':"SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid) FROM pg_constraint WHERE connamespace='public'::regnamespace ORDER BY 1,2",
            'indexes':"SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY 1,2",
            'triggers':"SELECT c.relname,t.tgname,pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY 1,2",
        }.items():
            values = db.execute(query).fetchall()
            result['catalog'][label] = values
            result['catalog_digest'][label] = {'rows':len(values),'sha256':hashlib.sha256(json.dumps(values,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()}
        save(output, result)
        if metadata_only:
            print(json.dumps({'phase':phase,'metadata_only':True,'tables':len(tables),'complete':False}),flush=True)
            return
        if small_only:
            selected = result['reference_tables_selected']
            sizes = {table:db.execute('SELECT pg_total_relation_size(%s)', ('public.'+table,)).fetchone()[0] for table in selected}
            result['skipped_large_reference_tables'] = {table:size for table,size in sizes.items() if size >= 32*1024*1024}
            for table in selected:
                if table in result['skipped_large_reference_tables']:
                    continue
                result['references'][table] = table_fingerprint(db, table)
                save(output,result)
            result['complete'] = True
            result['scope'] = 'small_reference_tables_only'
            save(output,result)
            print(json.dumps({'phase':phase,'scope':result['scope'],'tables':len(result['references']),
                'skipped_large':len(result['skipped_large_reference_tables']),'complete':True}),flush=True)
            return
        for table in ([] if private_only else tables):
            result['table_counts'][table] = db.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier('public',table))).fetchone()[0]
            save(output, result)
            print(json.dumps({'phase':phase,'stage':'count','table':table,'rows':result['table_counts'][table]}),flush=True)
        users = [r[0] for r in db.execute('SELECT id FROM users ORDER BY id')]
        definitions = db.execute("SELECT table_name,column_name FROM information_schema.columns WHERE table_schema='public' AND column_name IN ('user_id','owner_id') AND data_type IN ('bigint','integer') ORDER BY table_name,column_name").fetchall()
        for table,column in [('users','id'),*definitions]:
            query = sql.SQL('SELECT row_to_json(t) FROM {} t WHERE {}=ANY(%s) ORDER BY row_to_json(t)::text').format(sql.Identifier('public',table),sql.Identifier(column))
            digest = hashlib.sha256(); count = 0
            for (value,) in db.execute(query,(users,)):
                digest.update(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()+b'\n'); count += 1
            result['private_state'][table+'.'+column] = {'rows':count,'sha256':digest.hexdigest()}
            save(output, result)
        if private_only:
            result['complete'] = True
            result['scope'] = 'private_user_owned_rows_only'
            save(output, result)
            print(json.dumps({'phase':phase,'scope':result['scope'],'groups':len(result['private_state']),'complete':True}),flush=True)
            return
        h = hashlib.sha256(); lines = 0
        with db.cursor().copy('COPY (SELECT o.id,o.run_id,r.source_id FROM source_observations o JOIN source_runs r ON r.id=o.run_id ORDER BY o.id) TO STDOUT') as copy:
            for chunk in copy:
                data = bytes(chunk); h.update(data); lines += data.count(b'\n')
        result['observation_origins'] = {'rows':lines,'sha256':h.hexdigest()}
        save(output, result)
        for table in result['reference_tables_selected']:
            result['references'][table] = table_fingerprint(db, table)
            save(output, result)
            print(json.dumps({'phase':phase,'stage':'reference','table':table,'rows':result['references'][table]['rows']}),flush=True)
        result['complete'] = True
        result['scope'] = 'full_candidate_baseline'
        result['finished_utc'] = time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
        save(output, result)
    print(json.dumps({'phase':phase,'complete':True,'tables':len(tables),'references':len(result['references'])}),flush=True)


def compare():
    before = json.loads((ROOT / 'inspection-before.json').read_text())
    after = json.loads((ROOT / 'inspection-after.json').read_text())
    if not before['complete'] or not after['complete'] or before.get('scope') != 'full_candidate_baseline' or after.get('scope') != 'full_candidate_baseline':
        raise ValueError('Both inspections must be complete')
    differences = []
    for key in ('system_identifier','manifest_sha256','observation_origins','witness_69659'):
        if before[key] != after[key]:
            differences.append(key)
    for group in ('table_counts','references','private_state','sequences'):
        for key,value in before[group].items():
            if after[group].get(key) != value:
                differences.append(group+'.'+key)
    if not all(version in after['schema_versions'] for version in before['schema_versions']):
        differences.append('schema_versions')
    result = {'matched':not differences,'differences':differences,
              'before_schema_max':max(row[0] for row in before['schema_versions']),
              'after_schema_max':max(row[0] for row in after['schema_versions'])}
    save(ROOT / 'inspection-comparison.json', result)
    print(json.dumps(result),flush=True)
    if differences:
        raise ValueError('Pre-existing candidate state changed')



if __name__ == '__main__':
    compare() if sys.argv[1] == 'compare' else run(sys.argv[1])
