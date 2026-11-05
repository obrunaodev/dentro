"""Create the upload's trust manifest from committed Git blobs, never the arrived directory."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


def manifest(revision):
    if re.fullmatch('[a-f0-9]{40}', revision) is None:
        raise ValueError('Use the full tested Git commit')
    resolved = subprocess.check_output(['git', 'rev-parse', revision + '^{commit}'], text=True).strip()
    if resolved != revision:
        raise ValueError('Manifest revision is not the requested commit')
    entries = subprocess.check_output(['git', 'ls-tree', '-r', '-z', revision, '--', 'backend']).split(b'\0')
    files = {}
    for entry in entries:
        if not entry:
            continue
        metadata, path = entry.split(b'\t', 1)
        mode, kind, _ = metadata.split(b' ')
        if kind != b'blob' or mode not in (b'100644', b'100755'):
            raise ValueError('Backend archive must contain regular committed files only')
        name = path.decode()
        body = subprocess.check_output(['git', 'show', revision + ':' + name])
        files[name] = hashlib.sha256(body).hexdigest()
    if not files:
        raise ValueError('Tested commit contains no backend files')
    return {'revision': revision, 'files': files}


if __name__ == '__main__':
    revision, destination = sys.argv[1:]
    body = (json.dumps(manifest(revision), sort_keys=True, separators=(',', ':')) + '\n').encode()
    with Path(destination).open('xb') as handle:
        handle.write(body)
    print(hashlib.sha256(body).hexdigest())
