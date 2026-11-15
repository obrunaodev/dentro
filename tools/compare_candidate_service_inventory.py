"""Compare pre-existing Docker container identities and running states for ST16."""
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/iaia/dentro-st16-20261115T2126')


def parse(text):
    result = {}
    for line in text.splitlines():
        identity,name,status = line.split(maxsplit=2)
        result[identity] = {'name':name,'running':status.startswith('Up ')}
    return result


def main():
    before = parse((ROOT/'services-before.txt').read_text())
    output = subprocess.check_output(['docker','ps','-a','--format','{{.ID}} {{.Names}} {{.Status}}'],text=True)
    (ROOT/'services-after.txt').write_text(output)
    after = parse(output)
    missing = [value['name'] for identity,value in before.items() if identity not in after]
    changed = [value['name'] for identity,value in before.items() if identity in after and value != after[identity]]
    result = {'preexisting':len(before),'missing':missing,'state_or_name_changed':changed,
              'scope':'container IDs, names and running/stopped state; restart counts not compared'}
    (ROOT/'services-comparison.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(json.dumps(result),flush=True)


if __name__ == '__main__':
    main()
