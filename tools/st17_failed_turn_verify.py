"""Verify the timed-out ST17 turn left its original scope unchanged."""
import hashlib,importlib.util,json,os
from pathlib import Path
import psycopg
ROOT=Path('/work'); KEY='8600ded5ea8779d8ed5b4034e1d17d86220014d7a47d6cbcce7d9b275cffa853'
spec=importlib.util.spec_from_file_location('worker',ROOT/'st17_worker-v2.py'); w=importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
x=json.loads((ROOT/('turn-'+KEY+'.json')).read_text()); expected={r['id']:r for r in x['snapshot']['rows']}
with psycopg.connect(os.environ['ST17_DATABASE_URL'],autocommit=True,options='-c default_transaction_read_only=on -c statement_timeout=30000') as db:
    state=db.execute('SELECT cursor,revision,max_attempts FROM observation_storage_conversions WHERE migration_id=%s',(w.PLAN['migration_id'],)).fetchone()
    ledger=db.execute('SELECT count(*) FROM observation_storage_conversion_turns WHERE turn_key=%s',(KEY,)).fetchone()[0]
    rows=db.execute('''SELECT o.id,o.run_id,r.source_id,octet_length(o.payload),encode(sha256(convert_to(o.payload,'UTF8')),'hex'),o.payload_storage_version,o.payload_storage_generation FROM source_observations o JOIN source_runs r ON r.id=o.run_id WHERE o.id=ANY(%s) ORDER BY o.id''',(list(expected),)).fetchall()
    refs=w.query_refs(db,list(expected))
if state!=(x['start_cursor'],x['start_revision'],3) or ledger!=0 or len(rows)!=len(expected): raise ValueError('Failed turn checkpoint changed')
for identity,run,source,size,sha,version,generation in rows:
    r=expected[identity]
    if (run,hashlib.sha256(source.encode()).hexdigest(),size,sha,version,generation)!=(r['run_id'],r['source_sha256'],r['bytes'],r['sha256'],r['storage_version'],r['storage_generation']): raise ValueError('Failed turn source changed')
if (w.digest(refs),len(refs))!=(x['snapshot']['before_refs_sha256'],x['snapshot']['before_refs_count']): raise ValueError('Failed turn references changed')
result={'complete':True,'turn_key':KEY,'cursor':state[0],'revision':state[1],'max_attempts':state[2],
        'ledger_turns':ledger,'rows_verified':len(rows),'ids':[r[0] for r in rows],
        'raw_sha256_unchanged':True,'source_run_identity_unchanged':True,'reference_set_unchanged':True}
with (ROOT/'failed-turn-rollback-proof.json').open('x') as out: json.dump(result,out,indent=2,sort_keys=True); out.write('\n'); out.flush(); os.fsync(out.fileno())
print(json.dumps(result),flush=True)
