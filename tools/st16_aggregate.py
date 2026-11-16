"""Validate and combine ST16 integrity and baseline receipts without exporting values."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys

ROOT=Path('/home/iaia/dentro-st16-20261115T2126')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    data=path.read_bytes()
    return json.loads(data),hashlib.sha256(data).hexdigest()


def log_valid(kind, entries, code, text):
    prefix='checking heap table ' if kind=='table' else 'checking btree index '
    expected=[prefix+e['logged_name'] for e in entries]
    if kind=='table':
        expected += [prefix+e['toast_logged_name'] for e in entries if e['toast_logged_name']]
    return code==0 and all(name in text for name in expected)


def resume3_identity_valid(receipt, identity, plan, identity_sha, prior_sha):
    return (receipt.get('identity_sha256') == identity_sha and
            identity.get('prior_aggregate_sha256') == prior_sha and
            identity.get('catalog_sha256') == plan['catalog_sha256'] and
            identity.get('system_identifier') == plan['system_identifier'] and
            identity.get('control_sha256') == '686e632eef934a883296cae0c357391984f455a7fd5740bdb10954b9f46acf19')


def main(label):
    plan_path=ROOT/'amcheck-resume-plan.json'; plan=json.loads(plan_path.read_text())
    old_path=ROOT/'amcheck.json'; old=json.loads(old_path.read_text())
    manifest=sha(ROOT/'clone-manifest.jsonl')
    if sha(old_path)!=plan['source_checkpoint_sha256'] or manifest!=plan['manifest_sha256']:
        raise ValueError('Plan or original checkpoint identity mismatch')
    catalog_sha=hashlib.sha256(json.dumps(old['catalog'],sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if catalog_sha!=plan['catalog_sha256'] or old['system_identifier']!=plan['system_identifier']:
        raise ValueError('Catalog identity mismatch')
    batches=list(old['batches'].values())
    expected={(batch['kind'],entry['pattern']) for batch in batches for entry in batch['entries']}
    if len(expected)!=sum(len(batch['entries']) for batch in batches):
        raise ValueError('Duplicate catalog objects')
    retained=sorted(b['index'] for b in batches if b['status']=='passed')
    if retained!=plan['passed_batches_retained']:
        raise ValueError('Retained batches mismatch')
    pending=plan['pending_objects']
    if {(b['kind'],e['pattern']) for b in batches if b['status']!='passed' for e in b['entries']} != {(x['kind'],x['entry']['pattern']) for x in pending} or len({(x['kind'],x['entry']['pattern']) for x in pending})!=len(pending):
        raise ValueError('Resume objects do not exactly cover prior omissions')
    passed={}; errors=[]; containers=set(); inputs={'plan':sha(plan_path),'original_checkpoint':sha(old_path)}
    for batch in batches:
        if batch['status']!='passed': continue
        path=ROOT/f"amcheck-{batch['index']:04d}.log"
        if not log_valid(batch['kind'],batch['entries'],batch['exit'],path.read_text()):
            errors.append(f"original batch {batch['index']} log mismatch"); continue
        containers.add(batch['container'])
        for entry in batch['entries']:
            passed[(batch['kind'],entry['pattern'])]={'source':'original','log_sha256':sha(path)}
    paths=[ROOT/'resume-20261115T2232/checkpoint.json',ROOT/'resume-sidecar-20261115T2234/checkpoint.json',
           ROOT/'resume-paused-object-0433.json',ROOT/'resume-paused-object-0418.json',ROOT/'resume3-focus-result.json',ROOT/'resume-small-20261115T2244/checkpoint.json',
           ROOT/'resume-medium-20261115T2254/checkpoint.json']
    for path in paths:
        if not path.exists(): continue
        checkpoint,checkpoint_sha=load(path); inputs[str(path.relative_to(ROOT))]=checkpoint_sha
        if checkpoint.get('plan_sha256')!=sha(plan_path):
            errors.append(str(path)+' plan mismatch'); continue
        if path.name == 'resume3-focus-result.json':
            identity_path=ROOT/'resume3-identity.json'
            identity=json.loads(identity_path.read_text())
            if not resume3_identity_valid(checkpoint,identity,plan,sha(identity_path),sha(ROOT/'resume-aggregate-final.json')):
                errors.append('resume3 focus identity mismatch'); continue
        for key,result in checkpoint['objects'].items():
            index=int(key)
            if index<0 or index>=len(pending):
                errors.append(f'{path}: index outside plan'); continue
            if result['status']!='passed': continue
            obj=pending[index]; log_path=ROOT/result['log_path'] if 'log_path' in result else path.parent/f'{index:04d}.log'
            if not log_path.exists() or sha(log_path)!=result['log_sha256'] or not log_valid(obj['kind'],[obj['entry']],result['exit'],log_path.read_text()):
                errors.append(f'{path}: {index} log mismatch'); continue
            containers.add(result['container'])
            passed[(obj['kind'],obj['entry']['pattern'])]={'source':str(path.relative_to(ROOT)),'log_sha256':sha(log_path)}
    names=sorted(containers)
    for offset in range(0,len(names),100):
        chunk=names[offset:offset+100]
        inspected=subprocess.run(['docker','inspect','--format','{{.Name}}|{{.State.Status}}|{{.State.ExitCode}}',*chunk],capture_output=True,text=True)
        if inspected.returncode!=0:
            errors.append('Container inspection failed')
            continue
        states={name.lstrip('/'): (status,exit_code) for name,status,exit_code in (line.split('|') for line in inspected.stdout.splitlines())}
        errors.extend('Container state mismatch: '+name for name in chunk if states.get(name)!=('exited','0'))
    actual=set(passed)
    if not actual <= expected:
        raise ValueError('Unexpected passed object')
    baseline_path=ROOT/'full-baseline-20261115T2232/checkpoint.json'
    baseline,inputs['baseline']=load(baseline_path)
    refs=['collection_manifests','collection_resources','contest_candidates','linked_resource_origins','source_linked_offsets','source_runs','worker_jobs']
    table_passed=[name for name,value in baseline['tables'].items() if 'fingerprint' in value]
    ranges_path=ROOT/'observation-ranges-20261115T2240/checkpoint.json'
    ranges,inputs['ranges']=load(ranges_path)
    items=ranges['ranges']; bounds=ranges['bounds']; next_id=bounds['min']; value_rows=origin_rows=missing=0
    for item in items:
        if item['lower_inclusive']!=next_id or item['upper_inclusive']<next_id:
            raise ValueError('Range partition is not contiguous')
        next_id=item['upper_inclusive']+1
        if 'values' in item: value_rows+=item['values']['rows']
        if 'origin' in item: origin_rows+=item['origin']['rows']; missing+=item['origin']['missing_runs']
        if 'values' in item and 'origin' in item and item['values']['rows']!=item['origin']['rows']:
            raise ValueError('Range origin counts mismatch')
    if (next_id!=bounds['max']+1 or ranges['manifest_sha256']!=manifest or baseline['manifest_sha256']!=manifest
            or ranges['system_identifier']!=plan['system_identifier'] or baseline['system_identifier']!=plan['system_identifier']):
        raise ValueError('Range or baseline identity mismatch')
    full_ranges=all('values' in x and 'origin' in x for x in items)
    if ranges['complete'] and (not full_ranges or value_rows!=bounds['count'] or origin_rows!=bounds['count']):
        raise ValueError('Range completion proof inconsistent')
    if ranges['complete']:
        for key in ('values','origin'):
            parts=[x[key] for x in items]; aggregate=ranges[key]
            total=sum(int(x['sha256_sum_mod_2_256'],16) for x in parts) % (1 << 256)
            xor=0
            for part in parts: xor ^= int(part['sha256_xor'],16)
            if aggregate['rows']!=sum(x['rows'] for x in parts) or int(aggregate['sha256_sum_mod_2_256'],16)!=total or int(aggregate['sha256_xor'],16)!=xor:
                raise ValueError('Range aggregate digest mismatch')
            if key=='origin' and aggregate['missing_runs']!=missing:
                raise ValueError('Range missing-run aggregate mismatch')
    complete_baseline = (len(table_passed)==len(baseline['tables']) and bool(baseline['observation_origins']))
    if baseline['complete'] != complete_baseline:
        raise ValueError('Baseline completion flag inconsistent')
    result={'inputs':inputs,'identity':plan['system_identifier'],'manifest_sha256':manifest,
        'integrity':{'complete':actual==expected and not errors and not plan['non_btree_indexes'] and not plan['orphan_toast'],
            'expected':len(expected),'passed':len(actual),'pending':len(expected-actual),
            'pending_objects':[{'kind':kind,'pattern':pattern} for kind,pattern in sorted(expected-actual)],
            'non_btree_indexes':len(plan['non_btree_indexes']),'orphan_toast':len(plan['orphan_toast']),'errors':errors},
        'baseline':{'complete':complete_baseline,'total_tables':len(baseline['tables']),'tables_fingerprinted':len(table_passed),
            'missing_tables':sorted(set(baseline['tables'])-set(table_passed)),
            'large_reference_tables_passed':[name for name in refs if name in table_passed],
            'origin_complete':bool(baseline['observation_origins'])},
        'ranges':{'complete':ranges['complete'],'total':len(items),'values_completed':sum('values' in x for x in items),
            'origins_completed':sum('origin' in x for x in items),'value_rows':value_rows,'origin_rows':origin_rows,
            'missing_runs_in_completed_ranges':missing,'origins_qualified':bool(ranges['complete'] and missing==0),'expected_rows':bounds['count']}}
    path=ROOT/f'resume-aggregate-{label}.json'
    with path.open('x') as output: json.dump(result,output,sort_keys=True,indent=2); output.write('\n')
    print(json.dumps({k:v for k,v in result.items() if k in ('integrity','baseline','ranges')},sort_keys=True))


if __name__=='__main__': main(sys.argv[1])
