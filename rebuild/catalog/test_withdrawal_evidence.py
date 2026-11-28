"""Reject tampered copies of a real sanitized B2.3 checkpoint set."""
import argparse
import json
from pathlib import Path
import shutil
import tempfile

from rebuild.catalog.verify_withdrawal import verify


def check_tampering(directory):
    """Check real evidence first, then independently corrupt each proof boundary."""
    if not isinstance(directory, Path) or not directory.is_dir():
        raise ValueError('Expected withdrawal evidence directory')
    verify(directory)
    mutations = (
        ('stale-vps', lambda state:state['projection'][0].__setitem__(3,'changed-sync-time')),
        ('stale-vps', lambda state:state['projection'][0].__setitem__(2,'current')),
        ('historical', lambda state:state.__setitem__('payload_digest','0'*64)),
        ('stale-iaia', lambda state:state['outbox'][0][3].__setitem__('disposition','denied')),
        ('stale-iaia', lambda state:state['outbox_created_at'][0].__setitem__(1,'changed-time')),
        ('rejected-vps', lambda state:state['lane'][0].__setitem__(1,999)),
        ('stale-api', lambda state:state['items'].append({'id':'resurrected'})),
    )
    with tempfile.TemporaryDirectory() as temporary:
        copied = Path(temporary)
        for source in directory.glob('*.json'):
            shutil.copyfile(source,copied/source.name)
        for name,mutate in mutations:
            target = copied/(name+'.json')
            original = target.read_text()
            state = json.loads(original)
            mutate(state)
            target.write_text(json.dumps(state))
            try:
                verify(copied)
            except AssertionError:
                pass
            else:
                raise AssertionError('Tampered checkpoint accepted: '+name)
            target.write_text(original)
    return len(mutations)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    args = parser.parse_args()
    print(f'PASS: valid committed evidence accepted; {check_tampering(args.directory)} independent checkpoint corruptions rejected')
