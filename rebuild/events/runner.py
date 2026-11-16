"""Capture, replay and report a finite official event route; no catalog admission."""
import argparse
import http.client
import json
from pathlib import Path
import sys
from rebuild.events.transport import fetch
from rebuild.institutions.source import canonical, decode


def retained(directory, policy):
    """Read exact retained source receipts, never expected answers or extracted text."""
    if not isinstance(directory, Path):
        raise ValueError('Evidence directory required')
    manifest = decode((directory / 'manifest.json').read_bytes())
    captures = {}
    for key, receipt in manifest['documents'].items():
        if key not in policy['documents']:
            raise ValueError('Unexpected retained source')
        captures[key] = {**receipt, 'raw': (directory / (key + '.bin')).read_bytes()}
    return captures, manifest['failures']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('action', choices=('capture', 'assess', 'import', 'report'))
    args = parser.parse_args()
    policy = decode(args.policy.read_bytes())
    if args.action == 'capture':
        # Acquisition remains usable without a PDF runtime or database credential.
        documents, failures = {}, []
        import time
        deadline, total = time.monotonic() + 150, 0
        for key, spec in policy['documents'].items():
            try:
                receipt = fetch(spec['url'], [spec['url']] + spec.get('redirects', []), deadline)
                total += len(receipt['raw'])
                if total > 24 * 1024 * 1024:
                    raise ValueError('Capture byte budget exceeded')
                args.evidence.mkdir(parents=True, exist_ok=True)
                (args.evidence / (key + '.bin')).write_bytes(receipt.pop('raw'))
                documents[key] = receipt
            except (OSError, ValueError, http.client.HTTPException) as error:
                failures.append({'source': key, 'reason': type(error).__name__})
        (args.evidence / 'manifest.json').write_bytes(canonical({'documents': documents, 'failures': failures}))
        print(json.dumps({'captured': len(documents), 'failures': failures}))
        return
    from rebuild.events.proof import assess
    if args.action == 'assess':
        print(json.dumps(assess(policy, *retained(args.evidence, policy)), ensure_ascii=False))
        return
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
    from rebuild.institutions.sync import connect
    from rebuild.events.store import record, report
    with connect() as connection:
        result = (report(connection, policy) if args.action == 'report'
                  else record(connection, policy, *retained(args.evidence, policy)))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
