"""Create and advance a private queue manifest on an isolated, frozen database copy."""
import argparse
import json
import os
from pathlib import Path

from app.ingestion_migrate import ReadOnlyRepository
from app.ingestion_queue_manifest import assess_duplicates, capture_batch, create_manifest, manifest_summary


def main():
    """Run one bounded, read-only manifest operation against an explicit copy."""
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=('create', 'batch', 'duplicates', 'summary'))
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--snapshot-id', required=True)
    parser.add_argument('--as-of', type=int, help='Unix time used to classify leases; required when creating')
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--max-batches', type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.max_batches <= 50:
        raise ValueError('Maximum batches must be between 1 and 50')
    if os.environ.get('DENTRO_C13_ISOLATED_COPY') != '1' or os.environ.get('PGHOST') != '127.0.0.1':
        raise ValueError('Requires an isolated frozen copy on loopback')
    repo = ReadOnlyRepository('host=127.0.0.1', '/unused')
    if args.operation == 'create':
        result = create_manifest(repo, args.manifest, args.snapshot_id, args.as_of)
    elif args.operation in ('batch', 'duplicates'):
        captured = 0
        for _ in range(args.max_batches):
            result = (capture_batch(repo, args.manifest, args.snapshot_id, args.limit) if args.operation == 'batch'
                      else assess_duplicates(args.manifest, args.snapshot_id, args.limit))
            captured += result['captured' if args.operation == 'batch' else 'assessed']
            if result['complete']:
                break
        result['captured' if args.operation == 'batch' else 'assessed'] = captured
    else:
        result = manifest_summary(args.manifest)
        if result['snapshot_id'] != args.snapshot_id:
            raise ValueError('Manifest belongs to a different frozen copy')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
