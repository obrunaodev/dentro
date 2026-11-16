"""Seal the one-object ST16 retry without replacing earlier evidence."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path('/home/iaia/dentro-st16-20261115T2126')
NAME = 'dentro-st16-resume3-focus'
IMAGE = 'sha256:e684c11a6c7c127c1b7602063cc6a13db0a12b62dfd770d83936c089751d498d'
TARGET = 'public.source_observation_focus'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate(info, plan):
    host = info['HostConfig']
    if (info['State']['Running'] or info['Image'] != IMAGE or host['NetworkMode'] != 'none' or
        host['NanoCpus'] != 500000000 or host['Memory'] != 134217728 or not host['ReadonlyRootfs']):
        raise ValueError('Retry container is not stopped or its identity differs')
    cmd = info['Config']['Cmd']
    expected_cmd = ['pg_amcheck','-h','/socket','-U','dentro','-d','dentro','--verbose','--heapallindexed','-i',TARGET]
    if cmd != expected_cmd or not any(value.startswith('PGOPTIONS=') and 'default_transaction_read_only=on' in value for value in info['Config']['Env']):
        raise ValueError('Retry command does not match the expected index')
    mounts = [mount for mount in info['Mounts'] if mount['Type'] == 'bind']
    if len(mounts) != 1 or mounts[0]['Source'] != str(ROOT/'socket') or mounts[0]['Destination'] != '/socket':
        raise ValueError('Retry socket mount differs')
    matches = [i for i, item in enumerate(plan['pending_objects']) if item['kind']=='index' and item['entry']['pattern']==TARGET]
    if matches != [418]:
        raise ValueError('Retry plan does not bind the expected object')
    return matches[0]


def main():
    plan_path = ROOT/'amcheck-resume-plan.json'
    plan = json.loads(plan_path.read_text())
    info = json.loads(subprocess.check_output(['docker','inspect',NAME], text=True))[0]
    index = validate(info, plan)
    result = subprocess.run(['docker','logs',NAME], capture_output=True, text=True, check=True)
    log = result.stdout+result.stderr
    log_path = ROOT/'resume3-focus.log'
    with log_path.open('x') as output:
        output.write(log)
        output.flush()
        os.fsync(output.fileno())
    expected = 'checking btree index '+plan['pending_objects'][index]['entry']['logged_name']
    code = info['State']['ExitCode']
    status = 'passed' if code == 0 and expected in log else 'failed'
    receipt = {'plan_sha256':sha(plan_path), 'identity_sha256':sha(ROOT/'resume3-identity.json'),
               'objects':{str(index):{'status':status,'exit':code,'container':NAME,
                           'log_path':log_path.name,'log_sha256':sha(log_path)}},
               'started':info['State']['StartedAt'],'finished':info['State']['FinishedAt']}
    path = ROOT/'resume3-focus-result.json'
    with path.open('x') as output:
        json.dump(receipt, output, indent=2, sort_keys=True)
        output.write('\n')
        output.flush()
        os.fsync(output.fileno())
    print(json.dumps({'status':status,'exit':code,'log_sha256':sha(log_path)}),flush=True)


if __name__ == '__main__':
    main()
