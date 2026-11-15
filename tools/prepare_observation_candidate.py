"""Copy a stopped PostgreSQL directory with verified per-file checkpoints."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import time

SOURCE = Path('/source')
ROOT = Path('/task')
TARGET = ROOT / 'working'
MANIFEST = ROOT / 'clone-manifest.jsonl'
DEADLINE = float(os.environ['ST16_COPY_DEADLINE'])
RATE = 120 * 1024 * 1024
CHUNK = 4 * 1024 * 1024


class Throttle:
    def __init__(self):
        self.started = time.monotonic()
        self.bytes = 0

    def advance(self, size):
        self.bytes += size
        delay = self.bytes / RATE - (time.monotonic() - self.started)
        if delay > 0:
            time.sleep(delay)
        if time.time() >= DEADLINE:
            raise TimeoutError('Clone deadline reached; per-file manifest is resumable')


def digest_file(path, throttle):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while data := stream.read(CHUNK):
            digest.update(data)
            throttle.advance(len(data))
    return digest.hexdigest()


def record(stream, item):
    stream.write(json.dumps(item, sort_keys=True, separators=(',', ':')) + '\n')
    stream.flush()
    os.fsync(stream.fileno())


def copy_file(source, target, info, throttle):
    partial = target.with_name(target.name + '.st16-partial')
    if partial.exists():
        raise ValueError('Unrecorded partial file exists; preserve it for explicit recovery')
    digest = hashlib.sha256()
    with source.open('rb') as reader, partial.open('xb') as writer:
        while data := reader.read(CHUNK):
            digest.update(data)
            throttle.advance(len(data))
            writer.write(data)
            throttle.advance(len(data))
        writer.flush()
        os.fsync(writer.fileno())
    source_after = source.stat()
    if (source_after.st_size, source_after.st_mtime_ns, source_after.st_ino) != (info.st_size, info.st_mtime_ns, info.st_ino):
        raise ValueError('Cold source changed while copying')
    if digest_file(partial, throttle) != digest.hexdigest():
        raise ValueError('Copied file digest differs from source')
    os.chown(partial, info.st_uid, info.st_gid)
    os.chmod(partial, stat.S_IMODE(info.st_mode))
    os.utime(partial, ns=(info.st_atime_ns, info.st_mtime_ns))
    os.replace(partial, target)
    return digest.hexdigest()


def main():
    if os.environ.get('ST16_COLD_SOURCE') != '7703332848834527266':
        raise ValueError('Explicit cold source identity required')
    if time.time() >= DEADLINE:
        raise TimeoutError('Clone deadline already elapsed')
    TARGET.mkdir(mode=0o700, exist_ok=True)
    entries = sorted(SOURCE.rglob('*'))
    if any(path.is_symlink() or not (path.is_dir() or path.is_file()) for path in entries):
        raise ValueError('Source contains unsupported links or special files')
    completed = {}
    if MANIFEST.exists():
        for line in MANIFEST.read_text().splitlines():
            item = json.loads(line)
            if item['type'] == 'file':
                completed[item['path']] = item
    throttle = Throttle()
    dirs = [SOURCE, *(p for p in entries if p.is_dir())]
    for source in dirs:
        relative = source.relative_to(SOURCE)
        (TARGET / relative).mkdir(parents=True, exist_ok=True)
    files = [p for p in entries if p.is_file()]
    with MANIFEST.open('a', encoding='utf-8') as manifest:
        for index, source in enumerate(files, 1):
            info = source.stat()
            name = str(source.relative_to(SOURCE))
            target = TARGET / name
            old = completed.get(name)
            if old:
                if (info.st_size, info.st_mtime_ns, info.st_ino) != (old['size'], old['mtime_ns'], old['inode']):
                    raise ValueError('Previously copied source identity changed')
                if not target.is_file() or digest_file(target, throttle) != old['sha256']:
                    raise ValueError('Previously copied target no longer matches manifest')
                continue
            if target.exists():
                raise ValueError('Unrecorded target file exists')
            sha = copy_file(source, target, info, throttle)
            record(manifest, {'type':'file','path':name,'size':info.st_size,'mtime_ns':info.st_mtime_ns,
                'inode':info.st_ino,'mode':stat.S_IMODE(info.st_mode),'uid':info.st_uid,'gid':info.st_gid,'sha256':sha})
            if index % 100 == 0 or index == len(files):
                print(json.dumps({'files':index,'total_files':len(files),'io_bytes':throttle.bytes,
                    'seconds':time.monotonic()-throttle.started}), flush=True)
        for source in reversed(dirs):
            info = source.stat()
            target = TARGET / source.relative_to(SOURCE)
            os.chown(target, info.st_uid, info.st_gid)
            os.chmod(target, stat.S_IMODE(info.st_mode))
            os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
            record(manifest, {'type':'directory','path':str(source.relative_to(SOURCE)),
                'mode':stat.S_IMODE(info.st_mode),'uid':info.st_uid,'gid':info.st_gid,'mtime_ns':info.st_mtime_ns})
        record(manifest, {'type':'complete','files':len(files),'directories':len(dirs),'io_bytes':throttle.bytes})
    print(json.dumps({'complete':True,'files':len(files),'directories':len(dirs),
        'seconds':time.monotonic()-throttle.started}), flush=True)


if __name__ == '__main__':
    main()
