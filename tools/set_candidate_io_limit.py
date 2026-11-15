"""Limit I/O for a named, task-owned ST16 container without changing ancestors."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path('/home/iaia/dentro-st16-20261115T2126')
ALLOWED = {'dentro-st16-db-20261115','dentro-st16-checksums-20261115'}


def main(name):
    if name not in ALLOWED:
        raise ValueError('Not an ST16 candidate or checksum container')
    info = json.loads(subprocess.check_output(['docker','inspect',name],text=True))[0]
    if not info['State']['Running'] or info['HostConfig']['NetworkMode'] != 'none':
        raise ValueError('Target must be the running network-isolated task container')
    pid, identity = info['State']['Pid'],info['Id']
    line = Path(f'/proc/{pid}/cgroup').read_text().strip().splitlines()
    groups = [item.split(':',2)[2] for item in line if item.startswith('0::')]
    expected = f'/system.slice/docker-{identity}.scope'
    if groups != [expected] or not re.fullmatch(r'[a-f0-9]{64}',identity):
        raise ValueError('Unexpected owned cgroup identity')
    device = os.stat('/dev/nvme0n1').st_rdev
    if (os.major(device),os.minor(device)) != (259,0):
        raise ValueError('Unexpected backing device')
    control = Path('/sys/fs/cgroup') / expected.lstrip('/') / 'io.max'
    helper = f'dentro-st16-iolimit-{pid}'
    args = ['docker','run','--name',helper,'--network','none','--read-only','--cap-drop','ALL',
        '--cpus','0.25','--memory','64m','--mount',f'type=bind,src={control},dst=/io.max',
        'sha256:e684c11a6c7c127c1b7602063cc6a13db0a12b62dfd770d83936c089751d498d','sh','-c','printf "259:0 rbps=83886080 wbps=41943040\\n" > /io.max; cat /io.max']
    result = subprocess.run(args,capture_output=True,text=True,timeout=30,check=True)
    actual = control.read_text().strip()
    if '259:0 rbps=83886080 wbps=41943040' not in actual:
        raise ValueError('Owned I/O cap did not persist')
    receipt = {'container':name,'id':identity,'pid':pid,'cgroup':expected,'device':'259:0',
        'io_max':actual,'helper':helper,'utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}
    with (ROOT/'io-limits.jsonl').open('a') as output:
        output.write(json.dumps(receipt,sort_keys=True)+'\n')
        output.flush(); os.fsync(output.fileno())
    print(json.dumps(receipt),flush=True)


if __name__ == '__main__':
    main(sys.argv[1])
