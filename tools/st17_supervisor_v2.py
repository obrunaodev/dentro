"""Run distinct bounded ST17 worker invocations until the reserved verification window."""
import json,os,re,subprocess,time
from pathlib import Path
ROOT=Path('/home/iaia/dentro-st17-20261116T0051'); CUTOFF=1794792200
IMAGE='dentro-runtime:50f11e5'


def event(kind,**values):
    with (ROOT/'supervisor-v2.jsonl').open('a') as f:
        f.write(json.dumps({'event':kind,'utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),**values},sort_keys=True)+'\n'); f.flush(); os.fsync(f.fileno())


def main():
    info=json.loads(subprocess.check_output(['docker','inspect','dentro-st16-private-sealed'],text=True))[0]
    variables=[v.split('=',1)[1] for v in info['Config']['Env'] if v.startswith('ST16_DATABASE_URL=')]
    if len(variables)!=1: raise ValueError('Private socket connection unavailable')
    env={**os.environ,'ST17_DATABASE_URL':variables[0]}
    plan=json.loads((ROOT/'plan.json').read_text()); migration=plan['migration_id']
    if not re.fullmatch(r'observation-storage-[0-9a-f]{32}',migration): raise ValueError('Unexpected migration identity')
    query="SELECT cursor FROM observation_storage_conversions WHERE migration_id='"+migration+"'"
    previous=int(subprocess.check_output(['docker','exec','dentro-st16-db-20261115','psql','-h','/var/run/postgresql','-U','dentro','-d','dentro','-At','-v','ON_ERROR_STOP=1','-c',query],text=True).strip()); index=1
    while time.time()<CUTOFF:
        name=f'dentro-st17-v2-{index:04d}'
        args=['docker','run','-d','--name',name,'--network','none','--read-only','--cpus','0.5','--memory','768m',
              '-e','ST17_DATABASE_URL','--mount','type=bind,src=/home/iaia/dentro-st16-20261115T2126/socket,dst=/socket',
              '--mount',f'type=bind,src={ROOT},dst=/work',
              '--mount','type=bind,src=/home/iaia/dentro-st16-20261115T2126/release,dst=/proof,readonly',
              IMAGE,'python','/work/st17_worker-v2.py','continue']
        container=subprocess.run(args,env=env,text=True,capture_output=True,timeout=30,check=True).stdout.strip()
        event('invocation_started',index=index,container=name,start_cursor=previous)
        started=time.monotonic()
        while True:
            info=json.loads(subprocess.check_output(['docker','inspect',container],text=True,timeout=15))[0]['State']
            if not info['Running']: break
            if time.monotonic()-started>130 or time.time()>=1794792330:
                subprocess.run(['docker','stop','--time','3',container],capture_output=True,timeout=15)
                info=json.loads(subprocess.check_output(['docker','inspect',container],text=True,timeout=15))[0]['State']
                break
            time.sleep(2)
        log=subprocess.run(['docker','logs',container],text=True,capture_output=True,timeout=30)
        with (ROOT/f'worker-v2-{index:04d}.log').open('x') as f: f.write(log.stdout+log.stderr); f.flush(); os.fsync(f.fileno())
        events=[json.loads(line) for line in (ROOT/'worker.jsonl').read_text().splitlines()]
        ends=[x for x in events if x['event']=='worker_end']
        current=ends[-1]['cursor'] if ends else previous
        event('invocation_finished',index=index,container=name,exit=info['ExitCode'],start_cursor=previous,end_cursor=current)
        if info['ExitCode']!=0 or current<=previous:
            event('halt',reason='worker failed or did not advance',index=index); break
        previous=current; index+=1
    event('supervisor_stopped',last_cursor=previous,invocations=index-1)


if __name__=='__main__':
    try: main()
    except Exception as exc:
        event('supervisor_error',error_type=type(exc).__name__,message=str(exc)); raise
