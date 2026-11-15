"""Trial a bounded cache increase on the isolated ST16 database and restore it."""
import json
import os
from pathlib import Path
import signal
import subprocess
import time

ROOT=Path('/home/iaia/dentro-st16-20261115T2126')
NAME='dentro-st16-db-20261115'
EXPECTED='144dceeda0f5ae33ec8ff54ae89addb4711d0be15335d61f545be0af5682ad4f'
LOG=ROOT/'resume-cache-trial-20261115.jsonl'


def stop(signum, frame):
    raise InterruptedError('trial interrupted')


def command(args):
    return subprocess.run(args,text=True,capture_output=True,timeout=60,check=True).stdout.strip()


def inspect():
    return json.loads(command(['docker','inspect',NAME]))[0]


def sample(group,label):
    host=Path('/proc/meminfo').read_text()
    available=int(next(line.split()[1] for line in host.splitlines() if line.startswith('MemAvailable:')))*1024
    pressure=Path('/proc/pressure/memory').read_text()
    full=float(next(line.split()[1].split('=')[1] for line in pressure.splitlines() if line.startswith('full ')))
    state={'label':label,'utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'epoch':time.time(),
        'host_available_bytes':available,'host_memory_pressure':pressure.strip(),
        'memory_current':(group/'memory.current').read_text().strip(),
        'memory_max':(group/'memory.max').read_text().strip(),
        'memory_swap_max':(group/'memory.swap.max').read_text().strip(),
        'cpu_max':(group/'cpu.max').read_text().strip(),'io_max':(group/'io.max').read_text().strip(),
        'io_stat':(group/'io.stat').read_text().strip(), 'memory_stat':(group/'memory.stat').read_text().strip(),
        'memory_events':(group/'memory.events').read_text().strip()}
    with LOG.open('a') as f:
        f.write(json.dumps(state,sort_keys=True)+'\n'); f.flush(); os.fsync(f.fileno())
    return available,full


def main():
    if LOG.exists(): raise ValueError('Existing trial must be preserved')
    info=inspect()
    if (info['Id']!=EXPECTED or not info['State']['Running'] or info['HostConfig']['NetworkMode']!='none' or
        info['HostConfig']['Memory']!=2147483648 or info['HostConfig']['MemorySwap']!=4294967296 or
        info['HostConfig']['NanoCpus']!=1500000000):
        raise ValueError('Unexpected candidate or original resource configuration')
    group=Path('/sys/fs/cgroup/system.slice')/('docker-'+EXPECTED+'.scope')
    if '259:0 rbps=83886080 wbps=41943040' not in (group/'io.max').read_text():
        raise ValueError('Expected task-only I/O cap')
    available,full=sample(group,'before')
    if available<20*1024**3 or full>1:
        raise ValueError('Insufficient host memory headroom')
    signal.signal(signal.SIGTERM,stop); signal.signal(signal.SIGINT,stop)
    try:
        command(['docker','update','--memory','6g','--memory-swap','8g',NAME])
        info=inspect()
        if info['HostConfig']['Memory']!=6442450944 or info['HostConfig']['MemorySwap']!=8589934592:
            raise ValueError('Trial configuration did not persist')
        start=time.monotonic()
        while time.monotonic()-start < 150:
            available,full=sample(group,'trial')
            if available<20*1024**3 or full>1:
                print('Host headroom threshold reached; restoring.',flush=True)
                break
            time.sleep(10)
    finally:
        command(['docker','update','--memory','2g','--memory-swap','4g',NAME])
        info=inspect()
        sample(group,'restored')
        if info['HostConfig']['Memory']!=2147483648 or info['HostConfig']['MemorySwap']!=4294967296:
            raise ValueError('Original memory configuration not restored')
        print('Original candidate memory and swap limits restored.',flush=True)


if __name__=='__main__': main()
