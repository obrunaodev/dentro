"""Capture, replay and report a finite official event route; no catalog admission."""
import argparse
from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import sys
from rebuild.events.transport import fetch
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical
from rebuild.events.authorization_route import KIND, directory as authorization_directory


def retained(directory, policy):
    """Read exact retained source receipts, never expected answers or extracted text."""
    if not isinstance(directory, Path):
        raise ValueError('Evidence directory required')
    if policy.get('qualification_kind') == KIND:
        authorization_directory(policy)
    manifest_path = directory / 'manifest.json'
    if not 0 < manifest_path.stat().st_size <= 131072:
        raise ValueError('Expected a bounded capture manifest')
    manifest = decode(manifest_path.read_bytes())
    captures = {}
    for key, receipt in manifest['documents'].items():
        if key not in policy['documents']:
            raise ValueError('Unexpected retained source')
        path = directory / (key + '.bin')
        if not 0 < path.stat().st_size <= 3 * 1024 * 1024:
            raise ValueError('Expected a bounded retained source')
        captures[key] = {**receipt, 'raw': path.read_bytes()}
    if policy.get('qualification_kind') == KIND:
        return captures, manifest['failures'], manifest['attempt']
    return captures, manifest['failures']


def capture_authorization(policy, destination):
    """Publish a complete or explicitly failed capture as one fresh evidence directory."""
    import tempfile
    from rebuild.events.authorization_route import acquire
    if not isinstance(destination, Path) or destination.exists():
        raise ValueError('Use a new capture directory to preserve historical evidence')
    started = datetime.now(timezone.utc).isoformat()
    documents, failures = acquire(policy)
    attempt = {'started_at': started, 'finished_at': datetime.now(timezone.utc).isoformat()}
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        staging = Path(scratch) / 'capture'
        staging.mkdir()
        for key, receipt in documents.items():
            (staging / (key + '.bin')).write_bytes(receipt.pop('raw'))
        (staging / 'manifest.json').write_bytes(canonical({'documents': documents, 'failures': failures, 'attempt': attempt}))
        staging.rename(destination)
    return {'captured': len(documents), 'failures': failures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('action', choices=('capture', 'assess', 'import', 'report'))
    args = parser.parse_args()
    policy = decode(args.policy.read_bytes())
    if args.action == 'capture':
        if policy.get('qualification_kind') == KIND:
            print(json.dumps(capture_authorization(policy, args.evidence), ensure_ascii=False))
            return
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
    if args.action == 'assess':
        if policy.get('qualification_kind') == KIND:
            from rebuild.events.authorization import assess
        else:
            from rebuild.events.proof import assess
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
