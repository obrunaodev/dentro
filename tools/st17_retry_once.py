"""Retry exactly one unchanged timed-out turn once; never reset its durable budget."""
import importlib.util,json,os,signal,time
from pathlib import Path
ROOT=Path('/work'); KEY='8600ded5ea8779d8ed5b4034e1d17d86220014d7a47d6cbcce7d9b275cffa853'
spec=importlib.util.spec_from_file_location('worker',ROOT/'st17_worker-v2.py'); w=importlib.util.module_from_spec(spec); spec.loader.exec_module(w)

def expire(signum,frame): raise TimeoutError('One retry exceeded its invocation bound')


def main():
    proof=json.loads((ROOT/'failed-turn-rollback-proof.json').read_text())
    saved=json.loads((ROOT/('turn-'+KEY+'.json')).read_text())
    if not proof.get('complete') or proof['turn_key']!=KEY or proof['ledger_turns']!=0 or w.time.time()>=w.DEADLINE-130:
        raise ValueError('Unchanged failed-turn proof and available time required')
    repo=w.MigrationRepository(w.MIGRATOR); cursor,revision=w.cursor(repo)
    if (cursor,revision)!=(saved['start_cursor'],saved['start_revision']): raise ValueError('Durable cursor changed')
    with (ROOT/'retry1-start.json').open('x') as f:
        json.dump({'turn_key':KEY,'cursor':cursor,'revision':revision,'attempts':1},f); f.write('\n'); f.flush(); os.fsync(f.fileno())
    start=time.monotonic(); turn=w.prepare_conversion(repo,w.PLAN['migration_id'],w.PLAN['candidate_identity']['label'],w.PLAN['source_identity'],w.PLAN['policy_id'],cursor,seconds=115)
    prep=time.monotonic()-start
    snapshot=w.capture(turn)
    if turn.key!=KEY or snapshot!=saved['snapshot']: raise ValueError('Re-prepared turn or source evidence changed')
    start=time.monotonic()
    try:
        report=w.commit_conversion(repo,turn)
    except Exception as exc:
        with repo.connection() as db:
            durable=db.execute('SELECT result FROM observation_storage_conversion_turns WHERE turn_key=?',(KEY,)).fetchone()
        w.event('retry1_exception',turn_key=KEY,error_type=type(exc).__name__,sqlstate=getattr(exc,'sqlstate',None),durable=durable is not None)
        if durable is None: raise
        report=json.loads(durable['result'])
    commit=time.monotonic()-start; start=time.monotonic(); verification=w.verify(turn,report,snapshot); verify=time.monotonic()-start
    if not verification['normal'] or report['cursor']<=cursor: raise ValueError('Retry did not commit the expected advancing turn')
    result={**saved,'report':report,'verification':verification,'verified':True,'retry':1}
    with (ROOT/('turn-'+KEY+'-retry1.json')).open('x') as f: json.dump(result,f,indent=2,sort_keys=True); f.write('\n'); f.flush(); os.fsync(f.fileno())
    w.event('committed',turn_key=KEY,start_cursor=cursor,end_cursor=report['cursor'],input_bytes=report['input_bytes'],outcomes=report['outcomes'],verification=verification,timings={'prepare':prep,'capture':0.0,'commit':commit,'verify':verify},retry=1)
    print(json.dumps({'complete':True,'cursor':report['cursor'],'turn_key':KEY,'rows':verification['rows_verified']}),flush=True)


if __name__=='__main__':
    signal.signal(signal.SIGALRM,expire); signal.alarm(120)
    try: main()
    finally: signal.alarm(0)
