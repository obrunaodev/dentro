"""Independently re-read committed ST17 scope, retaining per-record digest evidence."""
import hashlib,importlib.util,json,os,signal,time
from pathlib import Path
import psycopg
ROOT=Path('/work'); DEADLINE=float(os.environ['ST17_VERIFY_DEADLINE'])
spec=importlib.util.spec_from_file_location('worker',ROOT/'st17_worker-v2.py'); w=importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
OUT=ROOT/'scope-audit'


def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def save(state):
    temp=OUT/'checkpoint.tmp'
    with temp.open('w') as f: json.dump(state,f,sort_keys=True,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
    os.replace(temp,OUT/'checkpoint.json')


def expire(signum,frame): raise TimeoutError('Scoped audit deadline reached')


def main():
    files=[]
    for path in ROOT.glob('turn-*.json'):
        item=json.loads(path.read_text())
        if item.get('verified') and 'report' in item: files.append((item['start_cursor'],path,item))
    files.sort(key=lambda t:t[0])
    if not files: raise ValueError('No verified committed turns')
    expected=0; keys=set()
    for cursor,path,item in files:
        if cursor!=expected or item['turn_key'] in keys: raise ValueError('Committed turn chain has a gap or duplicate')
        keys.add(item['turn_key']); expected=item['report']['cursor']
    plan_sha=sha(ROOT/'plan.json'); worker_sha=sha(ROOT/'st17_worker-v2.py'); script_sha=sha(Path(__file__))
    OUT.mkdir(exist_ok=False)
    state={'complete':False,'system_identifier':'7703332848834527266','plan_sha256':plan_sha,'worker_sha256':worker_sha,
           'script_sha256':script_sha,'expected_turns':len(files),'end_cursor':expected,'turns':{},'errors':[]}
    save(state)
    repo=w.MigrationRepository(w.MIGRATOR)
    signal.signal(signal.SIGALRM,expire); signal.alarm(max(1,int(DEADLINE-time.time())))
    try:
        with psycopg.connect(w.ADMIN,autocommit=True,options='-c default_transaction_read_only=on -c statement_timeout=30000') as admin, repo.connection() as db:
            db.execute('SET TRANSACTION READ ONLY'); db.execute("SET LOCAL statement_timeout='30s'")
            current=db.execute('SELECT cursor,revision FROM observation_storage_conversions WHERE migration_id=?',(w.PLAN['migration_id'],)).fetchone()
            if current['cursor']!=expected: raise ValueError('Durable cursor differs from committed receipt chain')
            for cursor,path,item in files:
                if time.time()>=DEADLINE-30: break
                ledger=db.execute('SELECT result FROM observation_storage_conversion_turns WHERE turn_key=?',(item['turn_key'],)).fetchone()
                if ledger is None or json.loads(ledger['result'])!=item['report']: raise ValueError('Turn ledger differs from receipt')
                rows=[]
                for before in item['snapshot']['rows']:
                    row=db.execute('''SELECT r.source_id,o.run_id,octet_length(o.payload) AS physical_bytes,o.payload_storage_version,o.payload_storage_generation
                        FROM source_observations o JOIN source_runs r ON r.id=o.run_id WHERE o.id=?''',(before['id'],)).fetchone()
                    source=row['source_id']; source_sha=hashlib.sha256(source.encode()).hexdigest()
                    if (row['run_id'],source_sha)!=(before['run_id'],before['source_sha256']): raise ValueError('Source/run identity changed')
                    if before['sha256'] is None:
                        if (row['physical_bytes'],row['payload_storage_version'],row['payload_storage_generation'])!=(before['physical_bytes'],before['storage_version'],before['storage_generation']): raise ValueError('Refused row metadata changed')
                        rows.append({'id':before['id'],'raw_verified':False,'reason':'qualified metadata-only unresolved'})
                        continue
                    loaded=w.load_observation(db,before['id'],source)
                    after_sha=hashlib.sha256(loaded.raw).hexdigest()
                    if (len(loaded.raw),after_sha)!=(before['bytes'],before['sha256']): raise ValueError('Reconstructed raw digest differs')
                    rows.append({'id':before['id'],'raw_verified':True,'bytes':before['bytes'],'before_sha256':before['sha256'],'after_sha256':after_sha})
                refs=w.query_refs(admin,[r['id'] for r in item['snapshot']['rows']]); snap=item['snapshot']
                key='expected_refs_sha256' if item['verification']['normal'] else 'before_refs_sha256'
                count_key='expected_refs_count' if item['verification']['normal'] else 'before_refs_count'
                if (w.digest(refs),len(refs))!=(snap[key],snap[count_key]): raise ValueError('Final scoped reference set differs')
                data={'turn_key':item['turn_key'],'receipt_sha256':sha(path),'rows':rows,'refs_sha256':w.digest(refs),'refs_count':len(refs)}
                out=OUT/('turn-'+item['turn_key']+'.json')
                with out.open('x') as f: json.dump(data,f,sort_keys=True,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
                state['turns'][item['turn_key']]={'receipt_sha256':sha(path),'audit_sha256':sha(out),'rows':len(rows),'raw_verified':sum(r['raw_verified'] for r in rows)}
                save(state)
                if len(state['turns'])%100==0: print(json.dumps({'turns':len(state['turns']),'of':len(files)}),flush=True)
    except Exception as exc:
        state['errors'].append({'type':type(exc).__name__,'message':str(exc)}); save(state); raise
    finally: signal.alarm(0)
    state['complete']=len(state['turns'])==len(files) and not state['errors']; save(state)
    print(json.dumps({'complete':state['complete'],'turns':len(state['turns']),'rows':sum(v['rows'] for v in state['turns'].values())}),flush=True)
    if not state['complete']: raise SystemExit(1)


if __name__=='__main__': main()
