"""Read exact, bounded ST17 ledger, fixture and reference accounting once."""
import json,os,time
from decimal import Decimal
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
ROOT=Path('/work'); ST16=Path('/st16'); plan=json.loads((ROOT/'plan.json').read_text()); fixture=json.loads((ROOT/'fixture.json').read_text())
expected_additions=sum(x['verification']['reference_additions'] for x in (json.loads(line) for line in (ROOT/'worker.jsonl').read_text().splitlines()) if x['event']=='committed')
old=json.loads((ST16/'post-schema-tables/checkpoint.json').read_text())['metadata']['new_table_rows']
if old['source_document_references']!=0 or old['observation_listing_keys']!=0: raise ValueError('Expected empty qualified baseline')
url=psycopg.conninfo.make_conninfo(os.environ['ST17_DATABASE_URL'],options='-c default_transaction_read_only=on -c statement_timeout=60000',connect_timeout='5')
if psycopg.conninfo.conninfo_to_dict(url).get('host')!='/socket': raise ValueError('Private socket required')
with psycopg.connect(url,row_factory=dict_row) as db:
    db.execute('SET TRANSACTION READ ONLY')
    ident=db.execute("SELECT system_identifier::text AS system,current_database() AS database,inet_server_addr() AS addr FROM pg_control_system()").fetchone()
    if (ident['system'],ident['database'],ident['addr'])!=('7703332848834527266','dentro',None): raise ValueError('Unexpected candidate')
    state=dict(db.execute('SELECT cursor,revision,max_attempts FROM observation_storage_conversions WHERE migration_id=%s',(plan['migration_id'],)).fetchone())
    remaining=db.execute('SELECT count(*) AS n FROM source_observations WHERE id>%s AND id<=%s',(state['cursor'],plan['ceiling'])).fetchone()['n']
    counts=[dict(row) for row in db.execute('''SELECT outcome,count(*) AS rows,coalesce(sum((receipt::jsonb->>'original_bytes')::bigint),0) AS original_bytes
        FROM observation_storage_conversion_items WHERE migration_id=%s GROUP BY outcome ORDER BY outcome''',(plan['migration_id'],))]
    totals=dict(db.execute('''SELECT count(*) AS items,count(DISTINCT observation_id) AS distinct_ids FROM observation_storage_conversion_items WHERE migration_id=%s''',(plan['migration_id'],)).fetchone())
    turns=dict(db.execute('''SELECT count(*) AS turns,count(DISTINCT turn_key) AS unique_turns,coalesce(sum((result::jsonb->>'input_bytes')::bigint),0) AS prepared_input_bytes FROM observation_storage_conversion_turns WHERE migration_id=%s''',(plan['migration_id'],)).fetchone())
    refs=dict(db.execute('''SELECT count(*) AS total,count(*) FILTER(WHERE i.observation_id IS NULL) AS outside_scope
        FROM source_document_references d LEFT JOIN observation_storage_conversion_items i ON i.migration_id=%s AND i.observation_id=d.observation_id''',(plan['migration_id'],)).fetchone())
    listing=dict(db.execute('''SELECT count(*) AS expected, count(*) FILTER(WHERE k.observation_id IS NULL) AS missing_or_mismatched
        FROM observation_storage_conversion_items i LEFT JOIN observation_listing_keys k ON k.observation_id=i.observation_id
          AND k.storage_generation=(i.receipt::jsonb->>'storage_generation')::bigint
          AND k.canonical_policy='python-json-sort-v1' AND k.original_sha256=i.receipt::jsonb->>'original_sha256'
          AND k.original_bytes=(i.receipt::jsonb->>'original_bytes')::integer
        WHERE i.migration_id=%s AND i.outcome IN ('converted','unchanged_small','already_converted')''',(plan['migration_id'],)).fetchone())
    listing['total']=db.execute('SELECT count(*) AS n FROM observation_listing_keys').fetchone()['n']
    listing['fixture']=db.execute("SELECT count(*) AS n FROM observation_listing_keys WHERE observation_id=%s AND canonical_policy='python-json-sort-v1' AND original_sha256=%s AND original_bytes=%s",(fixture['observation_id'],fixture['raw_sha256'],fixture['raw_bytes'])).fetchone()['n']
    before=json.loads((ST16/'metadata-before.json').read_text())['sequences']; seqs={}
    from psycopg import sql
    for full in before:
        schema,name=full.split('.',1); row=db.execute(sql.SQL('SELECT last_value,is_called FROM {}').format(sql.Identifier(schema,name))).fetchone(); seqs[full]=[row['last_value'],row['is_called']]
    expected=dict(before); expected['public.source_runs_id_seq']=[fixture['run_id'],True]; expected['public.source_observations_id_seq']=[fixture['observation_id'],True]
    control=dict(db.execute('SELECT mode,revision,write_policy_id FROM observation_storage_control WHERE id=1').fetchone())
result={'complete':True,'system_identifier':ident['system'],'migration_id':plan['migration_id'],'ceiling':plan['ceiling'],'state':state,
    'remaining_historical_rows':remaining,'outcomes':counts,'items':totals,'turns':turns,
    'references':{**refs,'expected_additions':expected_additions},'listing':listing,
    'sequences_match_expected_fixture':seqs==expected,'control':control,'fixture_id':fixture['observation_id'],
    'utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}
if (totals['items']!=totals['distinct_ids'] or turns['turns']!=turns['unique_turns'] or turns['turns']!=state['revision'] or
    refs['total']!=expected_additions or refs['outside_scope']!=0 or listing['missing_or_mismatched']!=0 or
    listing['total']!=listing['expected']+1 or listing['fixture']!=1 or seqs!=expected or control['mode']!='mixed' or control['write_policy_id']!=plan['policy_id']):
    result['complete']=False
with (ROOT/'final-accounting-v2.json').open('x') as f: json.dump(result,f,sort_keys=True,indent=2,default=lambda x: int(x) if isinstance(x,Decimal) else str(x)); f.write('\n'); f.flush(); os.fsync(f.fileno())
print(json.dumps(result,sort_keys=True,default=lambda x: int(x) if isinstance(x,Decimal) else str(x)),flush=True)
if not result['complete']: raise SystemExit(1)
