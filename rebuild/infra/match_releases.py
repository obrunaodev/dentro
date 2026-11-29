"""Compare the release trees captured on a host with this repository's history.

Input: the output of capture_release_manifests.sh, and a list of every blob in history, written in the shell
(git is unreliable from Python subprocesses on this Mac):

    git rev-list --objects --all | cut -d' ' -f1 \\
        | git cat-file --batch-check='%(objectname) %(objecttype)' | awk '$2 == "blob" {print $1}' > all-blobs.txt
    git ls-tree -r HEAD --format='%(objectname)%x09%(path)' > head.txt   # or a tag instead of HEAD

Usage: python3 -m rebuild.infra.match_releases CAPTURE all-blobs.txt head.txt

For each mounted source it reports how many files equal the target commit, how many differ but match some
committed version, and which files match no commit at all. Those last files exist only on the host: a redeploy
from the target commit would drop them.
"""
import sys


def sources(capture):
    current, out = None, {}
    for line in open(capture, encoding='utf-8'):
        line = line.rstrip('\n')
        if line.startswith('### source='):
            source, _, destination = line[len('### source='):].partition(' destination=')
            current = (source, destination)
            out[current] = {}
        elif line.startswith('#'):
            current = None
        elif current and '\t' in line:
            blob, path = line.split('\t', 1)
            out[current][path] = blob
    return out


def main(capture, all_blobs, target):
    known = {line.strip() for line in open(all_blobs) if line.strip()}
    head = {}
    for line in open(target, encoding='utf-8'):
        if '\t' in line:
            blob, path = line.rstrip('\n').split('\t', 1)
            head[path] = blob
    for (source, destination), files in sources(capture).items():
        same = [p for p, b in files.items() if head.get(p) == b]
        older = [p for p, b in files.items() if head.get(p) != b and b in known]
        unknown = [p for p, b in files.items() if b not in known]
        print(f'{source} -> {destination}: {len(files)} files, {len(same)} as target, '
              f'{len(older)} other committed versions, {len(unknown)} in no commit')
        for path in sorted(unknown):
            print(f'    in no commit: {path}')


if __name__ == '__main__':
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
