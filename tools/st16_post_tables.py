"""Checkpoint projected old-table comparisons after an isolated schema change."""
import importlib.util,json,os,time
from pathlib import Path
from psycopg import sql
spec=importlib.util.spec_from_file_location('baseline','/task/st16_full_baseline.py'); baseline=importlib.util.module_from_spec(spec); spec.loader.exec_module(baseline)
baseline.DEADLINE=float(os.environ['ST16_INSPECT_DEADLINE'])
ROOT=Path('/task'); OUT=ROOT/'post-schema-tables'


def save(state):
    tmp=OUT/'checkpoint.tmp'
    with tmp.open('w') as f: json.dump(state,f,sort_keys=True,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,OUT/'checkpoint.json')


def main():
    result=json.loads((ROOT/'resume-schema-result.json').read_text())
    before=json.loads((ROOT/'full-baseline-20261115T2232/checkpoint.json').read_text())
    metadata=json.loads((ROOT/'metadata-before.json').read_text())
    if not result['committed'] or result['manifest_sha256']!=before['manifest_sha256']: raise ValueError('Committed candidate schema proof required')
    OUT.mkdir(exist_ok=False)
    state={'complete':False,'system_identifier':result['system_identifier'],'manifest_sha256':result['manifest_sha256'],
        'tables':{},'metadata':{},'pending_manual_catalog_review':True}
    save(state)
    with baseline.connect() as db:
        identity=db.execute("SELECT system_identifier::text,current_database(),inet_server_addr(),current_setting('data_directory') FROM pg_control_system()").fetchone()
        if identity!=(result['system_identifier'],'dentro',None,'/var/lib/postgresql/data'): raise ValueError('Unexpected candidate')
        after_versions=db.execute('SELECT version,description FROM ingestion_schema_versions ORDER BY version').fetchall()
        old_versions=[tuple(x) for x in metadata['schema_versions']]
        state['metadata']['old_versions_preserved']=all(x in after_versions for x in old_versions)
        seqs={}
        for name in metadata['sequences']:
            schema,table=name.split('.',1)
            seqs[name]=list(db.execute(sql.SQL('SELECT last_value,is_called FROM {}').format(sql.Identifier(schema,table))).fetchone())
        state['metadata']['sequences_match']=seqs==metadata['sequences']
        state['metadata']['witness_matches']=list(db.execute('SELECT id,run_id,octet_length(payload),md5(payload) FROM source_observations WHERE id=69659').fetchone())==metadata['witness_69659']
        old_catalog=json.loads((ROOT/'resume-catalog-before.json').read_text())
        current=db.execute((ROOT/'st16_catalog_before.sql').read_text()).fetchone()[0]
        state['metadata']['old_columns_preserved']=all(item in current['columns'] for item in old_catalog['columns'])
        state['metadata']['old_triggers_preserved']=all(item in current['triggers'] for item in old_catalog['triggers'])
        state['metadata']['old_functions_changed']=[item[0] for item in old_catalog['functions'] if item not in current['functions']]
        state['metadata']['old_table_acls_changed']=[item[0] for item in old_catalog['table_acl'] if item not in current['table_acl']]
        old_tables=set(before['tables']); current_tables={r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
        state['metadata']['new_tables']=sorted(current_tables-old_tables)
        state['metadata']['removed_tables']=sorted(old_tables-current_tables)
        for name in sorted(current_tables-old_tables):
            state['metadata'].setdefault('new_table_rows',{})[name]=db.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier('public',name))).fetchone()[0]
        state['metadata']['storage_control']=list(db.execute('SELECT mode,revision,write_policy_id FROM observation_storage_control WHERE id=1').fetchone())
        save(state)
        for name,entry in before['tables'].items():
            if time.time()>=baseline.DEADLINE-30: break
            if name in ('source_observations','application_schema_state'): continue
            columns=entry['columns']; projection=sql.SQL(',').join(sql.Identifier(c) for c in columns)
            where=sql.SQL(' WHERE version = ANY({})').format(sql.Literal([row[0] for row in metadata['schema_versions']])) if name=='ingestion_schema_versions' else sql.SQL('')
            query=sql.SQL('COPY (SELECT row_to_json(t)::text FROM (SELECT {} FROM {}{}) t) TO STDOUT').format(projection,sql.Identifier('public',name),where)
            fingerprint=baseline.fingerprint(db,query)
            state['tables'][name]={'matches':fingerprint==entry['fingerprint'],'rows':fingerprint['rows']}
            save(state); print(json.dumps({'table':name,'matches':state['tables'][name]['matches']}),flush=True)
    save(state)
    print(json.dumps({'complete':False,'tables_checked':len(state['tables']),'post_observation_and_catalog_review_pending':True}),flush=True)


if __name__=='__main__': main()
