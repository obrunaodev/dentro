"""Validate complete cold-clone inventory and metadata before database startup."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

SOURCE = Path('/source')
TARGET = Path('/target')
MANIFEST = Path('/task/clone-manifest.jsonl')


def snapshot(root):
    result = {}
    for path in root.rglob('*'):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError('Unexpected link or special file in clone inventory')
        info = path.stat()
        result[str(path.relative_to(root))] = (path.is_dir(),info.st_size,info.st_mtime_ns,
            stat.S_IMODE(info.st_mode),info.st_uid,info.st_gid,info.st_ino)
    return result


def main():
    if os.environ.get('ST16_COLD_SOURCE') != '7703332848834527266':
        raise ValueError('Explicit cold source identity required')
    records = [json.loads(line) for line in MANIFEST.read_text().splitlines()]
    if not records or records[-1].get('type') != 'complete':
        raise ValueError('Clone manifest does not record completion')
    files = {r['path']:r for r in records if r['type'] == 'file'}
    dirs = {r['path']:r for r in records if r['type'] == 'directory'}
    if len(files) != sum(r['type']=='file' for r in records) or len(dirs) != sum(r['type']=='directory' for r in records):
        raise ValueError('Clone manifest contains duplicate paths')
    source, target = snapshot(SOURCE), snapshot(TARGET)
    expected = set(files) | (set(dirs) - {'.'})
    if set(source) != expected or set(target) != expected:
        raise ValueError('Clone path set differs from source or manifest')
    for name, item in files.items():
        a, b = source[name], target[name]
        expected_meta = (item['size'],item['mtime_ns'],item['mode'],item['uid'],item['gid'])
        if a[0] or b[0] or a[1:6] != expected_meta or b[1:6] != expected_meta or a[6] != item['inode']:
            raise ValueError('Clone file metadata or source identity changed')
        if not re.fullmatch('[a-f0-9]{64}',item['sha256']):
            raise ValueError('Invalid stored file digest')
    for name, item in dirs.items():
        if name == '.':
            continue
        a, b = source[name], target[name]
        expected_meta = (item['mtime_ns'],item['mode'],item['uid'],item['gid'])
        if not a[0] or not b[0] or a[2:6] != expected_meta or b[2:6] != expected_meta:
            raise ValueError('Clone directory metadata changed')
    if (len(files),len(dirs)) != (records[-1]['files'],records[-1]['directories']):
        raise ValueError('Clone manifest completion counts differ')
    print(json.dumps({'complete':True,'files':len(files),'directories':len(dirs),
        'bytes':sum(item['size'] for item in files.values()),'unexpected':0,'links':0,
        'manifest_sha256':hashlib.sha256(MANIFEST.read_bytes()).hexdigest()}), flush=True)


if __name__ == '__main__':
    main()
