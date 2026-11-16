"""Run bounded, checkpointed ST17 conversion turns on the isolated candidate."""
import hashlib,json,os,signal,sys,time
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
sys.path.insert(0,'/proof'); sys.path.insert(0,'/proof/backend')
from app.observation_storage import load_observation,prepare_storage,store_observation
from app.observation_storage_conversion import prepare_conversion,commit_conversion
from tools.normalize_observations import MigrationRepository
ROOT=Path('/work'); DEADLINE=1794792330; ADMIN=os.environ['ST17_DATABASE_URL']
PLAN=json.loads((ROOT/'plan.json').read_text()); MIGRATOR=psycopg.conninfo.make_conninfo(ADMIN,user='dentro_st17_migrator')
RUNTIME=psycopg.conninfo.make_conninfo(ADMIN,user='dentro_st17_runtime')


def event(kind,**values):
    with (ROOT/'worker.jsonl').open('a') as f:
        f.write(json.dumps({'event':kind,'utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),**values},sort_keys=True,default=str)+'\n'); f.flush(); os.fsync(f.fileno())


def digest(rows):
    return hashlib.sha256(json.dumps(sorted(rows),ensure_ascii=True,separators=(',',':')).encode()).hexdigest()


def documents(raw,obs,source):
    value=json.loads(raw); docs=value.get('documents') if isinstance(value,dict) else None
    if not isinstance(docs,list): return set()
    result=set()
    for doc in docs:
        if not isinstance(doc,dict): continue
        sha,url=doc.get('sha256'),doc.get('url')
        if isinstance(sha,str) and len(sha)==64 and all(c in '0123456789abcdef' for c in sha) and isinstance(url,str) and len(url)>0:
            result.add((sha,obs,source,url))
    return result


def query_refs(db,ids):
    return {tuple(row) for row in db.execute('SELECT digest,observation_id,source_id,document_url FROM source_document_references WHERE observation_id=ANY(%s)',(ids,)).fetchall()}


def raw_proof(item, physical_bytes):
    token=item['token']
    if token is None:
        if item['outcome']!='unresolved': raise ValueError('Missing qualified read token')
        return {'bytes':physical_bytes,'sha256':None,'raw_proof':'metadata_only_unresolved'}
    if token.original_bytes>32*1024*1024: raise ValueError('Qualified read exceeded input budget')
    return {'bytes':token.original_bytes,'sha256':token.original_sha256,'raw_proof':'qualified_token'}


def capture(turn):
    ids=[i['receipt']['identity']['id'] for i in turn.items]
    with psycopg.connect(ADMIN,autocommit=True) as db:
        db.execute("SET default_transaction_read_only=on"); db.execute("SET statement_timeout='30s'")
        rows=db.execute('''SELECT o.id,o.run_id,r.source_id,octet_length(o.payload),o.payload_storage_version,o.payload_storage_generation
            FROM source_observations o JOIN source_runs r ON r.id=o.run_id WHERE o.id=ANY(%s) ORDER BY o.id''',(ids,)).fetchall()
        refs=query_refs(db,ids)
    if len(rows)!=len(ids) or any(row[4]!=1 for row in rows): raise ValueError('Expected exact inline source rows')
    values={row[0]:row for row in rows}; add=set(); safe=[]
    for item in turn.items:
        receipt=item['receipt']; row=receipt['identity']; saved=values[row['id']]
        if (row['run_id'],row['source_id'],row['physical_bytes'],row['payload_storage_version'],row['payload_storage_generation'])!=(saved[1],saved[2],saved[3],saved[4],saved[5]): raise ValueError('Source identity drift')
        proof=raw_proof(item,saved[3])
        if item['outcome']=='converted': add |= documents(item['prepared'].original_text,row['id'],row['source_id'])
        safe.append({'id':saved[0],'run_id':saved[1],'source_sha256':hashlib.sha256(saved[2].encode()).hexdigest(),
                     'physical_bytes':saved[3],'storage_version':saved[4],'storage_generation':saved[5],**proof})
    return {'rows':safe,'before_refs_sha256':digest(refs),'before_refs_count':len(refs),
            'expected_refs_sha256':digest(refs|add),'expected_refs_count':len(refs|add),'additions':len((refs|add)-refs)}


def persist_before(turn,snapshot):
    path=ROOT/('turn-'+turn.key+'.json')
    data={'turn_key':turn.key,'start_cursor':turn.checkpoint['cursor'],'start_revision':turn.checkpoint['revision'],
          'prepared_cursor':turn.cursor,'input_bytes':turn.input_bytes,'snapshot':snapshot,'verified':False}
    with path.open('x') as f: json.dump(data,f,sort_keys=True,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
    return path,data


def verify(turn,report,snapshot):
    actual=[(row['id'],row['outcome']) for row in report['outcomes']]
    planned=[(i['receipt']['identity']['id'],i['outcome']) for i in turn.items]
    normal=actual==planned and report['cursor']==turn.cursor
    rolled=len(actual)==1 and report['cursor']==turn.checkpoint['cursor'] and actual[0][1] in ('unresolved','raced')
    if not normal and not rolled: raise ValueError('Unexpected committed outcome shape')
    ids=[row['id'] for row in snapshot['rows']]
    with psycopg.connect(ADMIN,autocommit=True) as db:
        db.execute('SET default_transaction_read_only=on'); db.execute("SET statement_timeout='30s'")
        refs=query_refs(db,ids)
    expected_sha=snapshot['expected_refs_sha256'] if normal else snapshot['before_refs_sha256']
    expected_count=snapshot['expected_refs_count'] if normal else snapshot['before_refs_count']
    if (digest(refs),len(refs))!=(expected_sha,expected_count): raise ValueError('Document reference set changed unexpectedly')
    repo=MigrationRepository(MIGRATOR)
    checked=metadata_only=0
    with repo.connection() as db:
        db.execute('SET TRANSACTION READ ONLY'); db.execute("SET LOCAL statement_timeout='5s'")
        for row in snapshot['rows']:
            current=db.execute('''SELECT r.source_id,o.run_id,octet_length(o.payload) AS physical_bytes,
                o.payload_storage_version,o.payload_storage_generation FROM source_observations o
                JOIN source_runs r ON r.id=o.run_id WHERE o.id=?''',(row['id'],)).fetchone()
            source=current['source_id']
            if hashlib.sha256(source.encode()).hexdigest()!=row['source_sha256'] or current['run_id']!=row['run_id']: raise ValueError('Source identity changed')
            if row['sha256'] is None:
                if (current['physical_bytes'],current['payload_storage_version'],current['payload_storage_generation']) != (row['physical_bytes'],row['storage_version'],row['storage_generation']):
                    raise ValueError('Unresolved row metadata changed')
                metadata_only+=1
                continue
            loaded=load_observation(db,row['id'],source)
            if (loaded.token.run_id,len(loaded.raw),hashlib.sha256(loaded.raw).hexdigest())!=(row['run_id'],row['bytes'],row['sha256']): raise ValueError('Reconstructed raw payload changed')
            checked+=1
    return {'rows_verified':checked,'metadata_only_unresolved':metadata_only,'refs_sha256':digest(refs),'refs_count':len(refs),'reference_additions':snapshot['additions'] if normal else 0,'normal':normal}



def fixture(repo,turn):
    if (ROOT/'fixture.json').exists(): raise ValueError('Fixture already exists')
    source='st17-isolated-concurrency-fixture'; text=json.dumps({'url':'https://st17.invalid/concurrency','act_text':'st17 concurrency fixture '*400,'documents':[]},separators=(',',':'))
    prepared=prepare_storage(text); assert prepared.content.storage_version==2
    with psycopg.connect(ADMIN) as db:
        db.execute("SET LOCAL statement_timeout='5s'")
        run=db.execute("INSERT INTO source_runs(source_id,status,checked_at,result) VALUES(%s,'partial','2026-11-16T00:00:00Z',%s) RETURNING id",(source,'{"st17_isolated_fixture":true}')).fetchone()[0]
    event('fixture_run_created',run_id=run)
    runtime=MigrationRepository(RUNTIME)
    with runtime.connection() as db:
        db.execute("SET LOCAL statement_timeout='5s'")
        stored=store_observation(db,prepared,run)
    if stored.observation_id<=PLAN['ceiling'] or stored.storage_version!=2: raise ValueError('Fixture is not a normalized above-ceiling write')
    with repo.connection() as db:
        current=db.execute('SELECT cursor,revision FROM observation_storage_conversions WHERE migration_id=?',(PLAN['migration_id'],)).fetchone()
    if current['cursor']!=turn.checkpoint['cursor'] or current['revision']!=turn.checkpoint['revision']: raise ValueError('New write advanced historical cursor')
    result={'run_id':run,'observation_id':stored.observation_id,'source_id':source,'raw_sha256':hashlib.sha256(text.encode()).hexdigest(),
            'raw_bytes':len(text.encode()),'storage_version':stored.storage_version,'ceiling':PLAN['ceiling'],'historical_cursor_before':current['cursor']}
    with (ROOT/'fixture.json').open('x') as f: json.dump(result,f,sort_keys=True,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
    event('above_ceiling_fixture',**result)
    return result


def cursor(repo):
    with repo.connection() as db:
        row=db.execute('SELECT cursor,revision FROM observation_storage_conversions WHERE migration_id=?',(PLAN['migration_id'],)).fetchone()
    return row['cursor'],row['revision']


def main(first):
    if time.time()>=DEADLINE-130: raise TimeoutError('Insufficient worker time remains')
    repo=MigrationRepository(MIGRATOR); position,revision=cursor(repo)
    if first and (position,revision)!=(0,0): raise ValueError('First turn requires fresh conversion')
    if not first and not (ROOT/'first-turn-complete.json').exists(): raise ValueError('First-turn checkpoint is missing')
    event('worker_start',first=first,cursor=position,revision=revision)
    invocation_start=time.monotonic(); count=0
    while time.time()<DEADLINE-130 and count<20 and time.monotonic()-invocation_start<110:
        remaining=min(115-(time.monotonic()-invocation_start),DEADLINE-time.time()-15)
        if remaining<=1: break
        started=time.monotonic()
        turn=prepare_conversion(repo,PLAN['migration_id'],PLAN['candidate_identity']['label'],PLAN['source_identity'],PLAN['policy_id'],position,seconds=remaining)
        prepare_seconds=time.monotonic()-started
        if not turn.items: event('no_more_items',cursor=position); break
        started=time.monotonic(); snapshot=capture(turn); path,state=persist_before(turn,snapshot); capture_seconds=time.monotonic()-started
        if first: fixture(repo,turn)
        started=time.monotonic()
        try:
            report=commit_conversion(repo,turn)
        except Exception as exc:
            with repo.connection() as db:
                durable=db.execute('SELECT result FROM observation_storage_conversion_turns WHERE turn_key=?',(turn.key,)).fetchone()
            event('commit_exception',turn_key=turn.key,error_type=type(exc).__name__,sqlstate=getattr(exc,'sqlstate',None),durable=durable is not None)
            if durable is None: raise
            report=json.loads(durable['result'])
        commit_seconds=time.monotonic()-started
        started=time.monotonic(); verification=verify(turn,report,snapshot); verify_seconds=time.monotonic()-started
        state.update(report=report,verification=verification,verified=True)
        tmp=path.with_suffix('.tmp')
        with tmp.open('w') as f: json.dump(state,f,sort_keys=True,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
        event('committed',turn_key=turn.key,start_cursor=position,end_cursor=report['cursor'],input_bytes=report['input_bytes'],
              outcomes=report['outcomes'],verification=verification, timings={'prepare':prepare_seconds,'capture':capture_seconds,'commit':commit_seconds,'verify':verify_seconds})
        if first:
            before_replay=cursor(repo); replay=commit_conversion(repo,turn); after_replay=cursor(repo)
            if replay!=report or before_replay!=after_replay: raise ValueError('Idempotent turn replay changed checkpoint')
            with (ROOT/'first-turn-complete.json').open('x') as f: json.dump({'turn_key':turn.key,'cursor':report['cursor'],'revision':after_replay[1],'replay_equal':True},f); f.write('\n'); f.flush(); os.fsync(f.fileno())
            event('first_turn_replay',turn_key=turn.key,cursor=report['cursor'],revision=after_replay[1]); break
        if not verification['normal'] or report['cursor']<=position: event('halt_nonadvancing',turn_key=turn.key); break
        position=report['cursor']; count+=1
    event('worker_end',first=first,cursor=cursor(repo)[0])


def expire(signum,frame):
    raise TimeoutError('ST17 invocation reached its 120-second bound')


if __name__=='__main__':
    signal.signal(signal.SIGALRM,expire); signal.alarm(120)
    try: main(sys.argv[1]=='first')
    except Exception as exc:
        signal.alarm(0); event('fatal',error_type=type(exc).__name__,sqlstate=getattr(exc,'sqlstate',None),message=str(exc)); raise
    finally: signal.alarm(0)
