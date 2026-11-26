"""Reconstruct bounded official responses from content-addressed HTTP receipts."""
from rebuild.listings.range_handoff import _body
from rebuild.listings.range_http import MIB, Response


def capture(receipts, url, directory, *, checksum=None, limit=3 * MIB):
    """Load the exact retained GET body and all verified predecessor URLs for a reader."""
    edges = {(row['parent'], row['sha256']) for row in receipts
             if row.get('url') == url and row.get('method') == 'GET' and row.get('status') == 200}
    digests = {value for _, value in edges}
    if len(digests) != 1:
        raise ValueError('Original or containing listing has missing or conflicting capture receipts')
    actual = digests.pop()
    if checksum is not None and actual != checksum:
        raise ValueError('Selected original differs from its captured digest')
    raw = _body(directory, actual, limit)
    return {parent for parent, _ in edges}, actual, Response(url, raw, 200, {})
