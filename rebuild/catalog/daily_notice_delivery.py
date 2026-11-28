"""Replay settled official handoffs into the signed notice outbox."""

import json
from time import monotonic

from rebuild.blind.handoff import _validated_size
from rebuild.blind.handoff_pdf_limits import REVIEWED_PDF_SCOPES
from rebuild.blind.handoff_transport import scoped_fetcher
from rebuild.blind.handoff_trust import edge_allowed
from rebuild.transport.spool import MAX_PUBLIC_PDF_BYTES, MAX_REVIEWED_PDF_BYTES
from rebuild.core.encoding import digest
from rebuild.catalog.notice_delivery import publish_reviewed_notices
from rebuild.catalog.notice_handoff_links import _read_artifact, opening_download, verify_handoff_links


def _opening_pdf(ref, url, policy, fetcher, deadline):
    target = edge_allowed(policy, ref['listing_url'], url)
    allowance = MAX_REVIEWED_PDF_BYTES if target['kind'] in REVIEWED_PDF_SCOPES else MAX_PUBLIC_PDF_BYTES
    receipt = fetcher(url, [url], deadline, max_bytes=allowance,
                      stream_pdf=True, redirects='direct')
    spool = receipt.get('pdf_spool')
    try:
        _validated_size(receipt, url, allowance, policy, stream_pdf=True, redirects='direct')
        if receipt['content_type'] != 'application/pdf':
            raise ValueError('Exact opening PDF required')
        raw = b''.join(spool.chunks(deadline)) if spool else receipt['raw']
        if not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-1024:]:
            raise ValueError('Complete opening PDF required')
        return raw
    finally:
        if spool:
            spool.close()


def deliver_handoff(connection, handoff, policy, *, fetcher=None, expected=None):
    """Verify bounded event referrals and publish only to existing signed openings."""
    report = json.loads(_read_artifact(handoff/'handoff.json', 8 * 1024 * 1024))
    candidates = [json.loads(line) for line in _read_artifact(
        handoff/'candidates.jsonl', 8 * 1024 * 1024).splitlines() if line]
    referrals = {json.dumps(ref, sort_keys=True) for branch in report['reports']
                 for ref in branch.get('parent_opening_referrals', ())
                 if expected is None or ref['listing_url'] == expected[1]}
    fetcher = scoped_fetcher(policy) if fetcher is None else fetcher
    deadline = monotonic() + 30
    results = []
    for item in sorted(referrals)[:8]:
        ref = json.loads(item)
        if monotonic() >= deadline:
            break
        url = ref['url']
        try:
            blobs = (handoff/'blobs').resolve()
            url = opening_download(blobs, ref, policy)
            pdf = _opening_pdf(ref, url, policy, fetcher, deadline)
            parent = verify_handoff_links(connection, blobs, policy, ref, pdf, candidates, opening_pdf_url=url)
            signed = parent.get('opening_identity') and parent['status'] == 'resolved'
            if expected is not None and parent['status'] == 'resolved' and (
                    not signed or parent['contest_id'] != expected[0]):
                parent = {'status': 'held', 'reason': 'verified_event_opening_changed'}
            elif signed and parent.get('verified_notice_links'):
                parent = publish_reviewed_notices(connection, parent, url, digest(pdf))
            results.append({'opening_url': ref['url'], 'event_url': ref['listing_url'], **parent})
        except (OSError, ValueError) as error:
            results.append({'opening_url': ref['url'], 'status': 'held', 'reason': str(error)[:240]})
    return {'referrals': len(referrals), 'attempts': results, 'unprocessed': len(referrals)-len(results)}
