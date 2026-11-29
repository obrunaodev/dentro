"""Snapshot the public catalog's concurso identities, or compare the live catalog with a snapshot."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from tools.opening_recall import capture


def identities(items):
    """Keep only what a refactor must not change: identity, revision, status and act list."""
    rows = {}
    for item in items:
        if item['contest_id'] in rows:
            raise ValueError(f"Contest {item['contest_id']} appears twice in the catalog")
        rows[item['contest_id']] = {'revision': item['revision'], 'lifecycle': item['lifecycle'],
                                    'institution': item['institution'],
                                    'acts': sorted(a['act_id'] for a in item['acts'])}
    return rows


def compare(before, after):
    """List contests that disappeared, appeared, or changed any kept field."""
    return {'missing': sorted(set(before) - set(after)), 'added': sorted(set(after) - set(before)),
            'changed': sorted(k for k in set(before) & set(after) if before[k] != after[k])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', default='http://localhost:18129')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--snapshot', type=Path, help='Write a new snapshot (must not exist)')
    action.add_argument('--compare', type=Path, help='Compare the live catalog with this snapshot')
    args = parser.parse_args()
    items, _, pages = capture(args.base)
    current = identities(items)
    if args.snapshot:
        if args.snapshot.exists():
            raise SystemExit(f'{args.snapshot} already exists')
        args.snapshot.write_text(json.dumps({'captured_at': datetime.now(timezone.utc).isoformat(),
                                             'base': args.base, 'pages': pages, 'contests': current},
                                            indent=1, ensure_ascii=False))
        print(json.dumps({'contests': len(current)}))
        return 0
    diff = compare(json.loads(args.compare.read_text())['contests'], current)
    print(json.dumps({'contests': len(current), **{k: len(v) for k, v in diff.items()}, 'detail': diff}, indent=1))
    return 1 if any(diff.values()) else 0


if __name__ == '__main__':
    sys.exit(main())
