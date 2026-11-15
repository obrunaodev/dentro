"""Checkpoint bounded PostgreSQL heap and B-tree checks on the named ST16 clone."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import time

ROOT = Path('/home/iaia/dentro-st16-20261115T2126')
DATABASE = 'dentro-st16-db-20261115'
SOCKET = ROOT / 'socket'
IMAGE = 'sha256:e684c11a6c7c127c1b7602063cc6a13db0a12b62dfd770d83936c089751d498d'
DEADLINE = float(os.environ['ST16_AMCHECK_DEADLINE'])
LOCK = threading.Lock()


def command(args, timeout=15):
    return subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=True).stdout.strip()


def sql(statement):
    return command(['docker','exec','-e','PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=30000',
        DATABASE,'psql','-h','/var/run/postgresql','-U','dentro','-d','dentro','-At','-v','ON_ERROR_STOP=1','-c',statement])


def persist(state):
    with LOCK:
        temporary = ROOT / 'amcheck.pending'
        temporary.write_text(json.dumps(state,indent=2,sort_keys=True)+'\n')
        os.replace(temporary, ROOT / 'amcheck.json')


def run_batch(batch, state):
    if time.time() >= DEADLINE - 30:
        return
    index, kind, entries = batch['index'],batch['kind'],batch['entries']
    name = f'dentro-st16-check-{index:04d}'
    limit = min(1200 if batch['slow'] else 300, max(1, int(DEADLINE-time.time()-20)))
    args = ['docker','run','-d','--name',name,'--network','none','--read-only','--cpus','0.5','--memory','128m',
        '-e',f'PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout={limit*1000}',
        '--mount',f'type=bind,src={SOCKET},dst=/socket',IMAGE,'pg_amcheck','-h','/socket','-U','dentro',
        '-d','dentro','--verbose','--heapallindexed']
    if kind == 'table':
        args.append('--no-dependent-indexes')
    for entry in entries:
        args += ['-t' if kind == 'table' else '-i',entry['pattern']]
    started, container = time.monotonic(), None
    try:
        container = command(args,30)
        while time.time() < DEADLINE - 15 and time.monotonic() - started < limit + 10:
            info = json.loads(command(['docker','inspect',container],15))[0]['State']
            if not info['Running']:
                break
            time.sleep(2)
        else:
            subprocess.run(['docker','stop','--time','5',container],capture_output=True,text=True,timeout=15)
            info = json.loads(command(['docker','inspect',container],15))[0]['State']
        log = subprocess.run(['docker','logs',container],capture_output=True,text=True,timeout=30)
        text = log.stdout+log.stderr
        (ROOT / f'amcheck-{index:04d}.log').write_text(text)
        prefix = 'checking heap table ' if kind == 'table' else 'checking btree index '
        expected = [prefix + entry['logged_name'] for entry in entries]
        if kind == 'table':
            expected += [prefix + entry['toast_logged_name'] for entry in entries if entry['toast_logged_name']]
        missing = [value for value in expected if value not in text]
        outcome = {'status':'passed' if info['ExitCode'] == 0 and not missing else 'failed',
                   'exit':info['ExitCode'],'missing_logged_checks':missing,
                   'seconds':time.monotonic()-started,'container':name}
    except (subprocess.SubprocessError, ValueError) as exc:
        if container:
            try:
                subprocess.run(['docker','stop','--time','5',container],capture_output=True,text=True,timeout=15)
            except subprocess.SubprocessError:
                pass
        outcome = {'status':'controller_error','error':type(exc).__name__,'seconds':time.monotonic()-started,'container':name}
    with LOCK:
        state['batches'][str(index)].update(outcome)
    persist(state)
    print(json.dumps({'index':index,'kind':kind,'objects':len(entries),**outcome}),flush=True)


def main():
    if os.environ.get('ST16_TARGET_SYSTEM_ID') != '7703332848834527266':
        raise ValueError('Expected explicit clone identity')
    info = json.loads(command(['docker','inspect',DATABASE]))[0]
    if not info['State']['Running'] or info['HostConfig']['NetworkMode'] != 'none':
        raise ValueError('Named isolated candidate is not running')
    identity = sql('SELECT system_identifier::text FROM pg_control_system()')
    if identity != '7703332848834527266' or sql("SELECT count(*) FROM pg_extension WHERE extname='amcheck'") != '1':
        raise ValueError('Candidate identity or amcheck extension is missing')
    query = """SELECT json_build_object('tables',
      (SELECT json_agg(json_build_array(n.nspname,c.relname,format('%I.%I',n.nspname,c.relname),
        tn.nspname,tc.relname,pg_relation_size(c.oid)) ORDER BY pg_relation_size(c.oid) DESC,n.nspname,c.relname)
       FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
       LEFT JOIN pg_class tc ON tc.oid=c.reltoastrelid LEFT JOIN pg_namespace tn ON tn.oid=tc.relnamespace
       WHERE c.relkind IN ('r','m') AND n.nspname NOT LIKE 'pg_temp_%' AND n.nspname NOT LIKE 'pg_toast_temp_%'),
      'toast', (SELECT json_agg(json_build_array(n.nspname,c.relname) ORDER BY n.nspname,c.relname)
       FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='t'),
      'indexes', (SELECT json_agg(json_build_array(n.nspname,c.relname,format('%I.%I',n.nspname,c.relname),a.amname)
       ORDER BY n.nspname,c.relname) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_am a ON a.oid=c.relam
       WHERE c.relkind='i' AND n.nspname NOT LIKE 'pg_temp_%' AND n.nspname NOT LIKE 'pg_toast_temp_%'))"""
    catalog = json.loads(sql(query))
    tables, indexes = catalog['tables'] or [], catalog['indexes'] or []
    unsupported = [row for row in indexes if row[3] != 'btree']
    def entry(row, table=False):
        return {'pattern':row[2], 'logged_name':f'"dentro.{row[0]}.{row[1]}"',
            'toast_logged_name':f'"dentro.{row[3]}.{row[4]}"' if table and row[3] else None}
    attached = {(row[3],row[4]) for row in tables if row[3]}
    orphan_toast = [row for row in (catalog['toast'] or []) if tuple(row) not in attached]
    slow = [row for row in indexes if row[1] == 'source_observation_url' and row[3] == 'btree']
    if len(slow) != 1:
        raise ValueError('Expected exact source_observation_url index')
    rest_indexes = [row for row in indexes if row[3] == 'btree' and row not in slow]
    batches = [{'kind':'index','entries':[entry(slow[0])],'slow':True}]
    large = [row for row in tables if row[5] >= 512*1024*1024]
    small = [row for row in tables if row[5] < 512*1024*1024]
    batches += [{'kind':'table','entries':[entry(row,True)],'slow':True} for row in large]
    for group,kind in ((small,'table'),(rest_indexes,'index')):
        for start in range(0,len(group),20):
            batches.append({'kind':kind,'entries':[entry(row,kind=='table') for row in group[start:start+20]],'slow':False})
    for index,batch in enumerate(batches):
        batch.update(index=index,status='pending')
    state = {'target':DATABASE,'system_identifier':identity,'manifest_sha256':hashlib.sha256((ROOT/'clone-manifest.jsonl').read_bytes()).hexdigest(),'deadline':DEADLINE,'catalog':catalog,
        'non_btree_indexes':unsupported,'orphan_toast':orphan_toast,
        'batches':{str(row['index']):row for row in batches},'complete':False}
    persist(state)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(run_batch,batch,state) for batch in batches]
        for future in as_completed(futures):
            future.result()
    state['complete'] = all(row['status']=='passed' for row in state['batches'].values()) and not unsupported and not orphan_toast
    persist(state)
    print(json.dumps({'complete':state['complete'],'batches':len(batches),'non_btree_indexes':len(unsupported),
        'orphan_toast':len(orphan_toast),'passed':sum(row['status']=='passed' for row in batches),
        'pending':sum(row['status']=='pending' for row in batches)}),flush=True)
    if not state['complete']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
