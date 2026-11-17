"""Replay only evidence bodies whose URLs the handoff reader actually derives."""
import json
from pathlib import Path
from rebuild.institutions.source import digest


def retained_fetcher(directory):
    """Build an offline HTTP-boundary substitute from bounded retained source receipts."""
    if not isinstance(directory, Path) or not 0 < (directory / 'manifest.json').stat().st_size <= 131072:
        raise ValueError('Bounded capture manifest required')
    manifest = json.loads((directory / 'manifest.json').read_bytes())
    if (not isinstance(manifest, dict) or not isinstance(manifest['documents'], list)
            or len(manifest['documents']) > 100 or not isinstance(manifest['failures'], list)
            or len(manifest['failures']) > 100):
        raise ValueError('Bounded capture documents and failures required')
    documents = {record['requested_url']: record for record in manifest['documents']}
    failures = {record['url']: record for record in manifest['failures']}
    if len(documents) != len(manifest['documents']) or len(failures) != len(manifest['failures']):
        raise ValueError('Ambiguous retained capture URLs')
    def read(url, allowed, deadline, *, max_bytes):
        if url in failures:
            raise ValueError('Retained capture failure: ' + failures[url]['reason'])
        if url not in documents:
            raise OSError('Derived URL absent from offline capture; no live request attempted')
        record = documents[url]
        path = (directory / record['file']).resolve()
        if not path.is_relative_to(directory.resolve()) or not 0 < path.stat().st_size <= max_bytes:
            raise ValueError('Retained body exceeds boundary or byte limit')
        raw = path.read_bytes()
        if digest(raw) != record['sha256']:
            raise ValueError('Retained capture digest mismatch')
        return {key: value for key, value in record.items() if key != 'file'} | {'raw': raw}
    return read
