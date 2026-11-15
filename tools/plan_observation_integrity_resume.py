"""Prepare an immutable per-object retry plan from an incomplete ST16 check."""
import hashlib
import json
import re
from pathlib import Path

ROOT = Path('/home/iaia/dentro-st16-20261115T2126')
IMAGE = 'sha256:e684c11a6c7c127c1b7602063cc6a13db0a12b62dfd770d83936c089751d498d'


def main():
    previous_path = ROOT/'amcheck.json'
    previous = json.loads(previous_path.read_text())
    manifest_sha = hashlib.sha256((ROOT/'clone-manifest.jsonl').read_bytes()).hexdigest()
    if previous.get('complete') or previous.get('system_identifier') != '7703332848834527266' or previous.get('manifest_sha256') != manifest_sha:
        raise ValueError('An identity-bound incomplete ST16 check is required')
    stopped = json.loads((ROOT/'candidate-stop.json').read_text())
    if stopped.get('exit') != 0 or stopped.get('container') != 'dentro-st16-db-20261115' or stopped.get('system_identifier') != previous['system_identifier'] or not re.fullmatch('[a-f0-9]{64}',stopped.get('control_sha256','')):
        raise ValueError('Clean stopped-candidate identity is required')
    output = ROOT/'amcheck-resume-plan.json'
    if output.exists():
        raise ValueError('Existing resume plan must be preserved')
    items, seen = [], set()
    passed = []
    for batch in previous['batches'].values():
        if batch['status'] == 'passed':
            passed.append(batch['index'])
            continue
        for entry in batch['entries']:
            key = (batch['kind'],entry['pattern'])
            if key in seen:
                raise ValueError('Repeated integrity object in prior inventory')
            seen.add(key)
            index = len(items)
            name = f'dentro-st16-resume-{index:04d}'
            args = ['docker','run','--name',name,'--network','none','--read-only','--cpus','0.5','--memory','128m',
                '-e','PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=1200000',
                '--mount',f'type=bind,src={ROOT / "socket"},dst=/socket',IMAGE,'pg_amcheck',
                '-h','/socket','-U','dentro','-d','dentro','--verbose','--heapallindexed']
            if batch['kind'] == 'table':
                args.append('--no-dependent-indexes')
            args += ['-t' if batch['kind']=='table' else '-i',entry['pattern']]
            items.append({'prior_batch':batch['index'],'kind':batch['kind'],'entry':entry,'argv':args})
    result = {'source_checkpoint_sha256':hashlib.sha256(previous_path.read_bytes()).hexdigest(),
        'manifest_sha256':manifest_sha,'candidate_control_sha256':stopped['control_sha256'],'system_identifier':previous['system_identifier'],
        'catalog_sha256':hashlib.sha256(json.dumps(previous['catalog'],sort_keys=True,separators=(',',':')).encode()).hexdigest(),
        'passed_batches_retained':sorted(passed),'pending_objects':items,
        'non_btree_indexes':previous['non_btree_indexes'],'orphan_toast':previous['orphan_toast'],
        'execution':'not started; rebind stopped clone, revalidate catalog and task-only I/O limits before any retry'}
    with output.open('x') as stream:
        json.dump(result,stream,indent=2,sort_keys=True); stream.write('\n')
    print(json.dumps({'planned_objects':len(items),'passed_batches_retained':len(passed),'executed':False}),flush=True)


if __name__ == '__main__':
    main()
