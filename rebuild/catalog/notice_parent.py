"""Resolve a notice's exact opening PDF against an existing reviewed contest."""

import argparse
import json
from pathlib import Path
import re

from psycopg.types.json import Jsonb

from rebuild.transport.spool import MAX_REVIEWED_PDF_BYTES
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url
from rebuild.institutions.sync import boundary
from rebuild.catalog.lifecycle_wire import public_snapshot, validate_envelope
from rebuild.catalog.opening_act_store import read_opening_act
from rebuild.delivery.contract import digest as envelope_digest


_LEGACY = """SELECT c.contest_id,c.review_proof_id,c.observation->>'issuer_binding_id'
FROM public.dentro_iaia_contest_opening c
JOIN public.dentro_iaia_public_document_origin o
  ON o.origin_id=c.observation#>>'{source,origin_id}'
WHERE c.review_proof_id=c.anchor_proof_id AND o.final_url=%s AND o.content_digest=%s
  AND c.observation#>>'{source,document_digest}'=%s
ORDER BY c.contest_id,c.review_proof_id LIMIT 2"""


_LIFECYCLE = """SELECT DISTINCT ON (s.contest_id) s.contest_id,s.snapshot,o.envelope,o.envelope_digest
FROM public.dentro_iaia_official_act_snapshot s
JOIN public.dentro_iaia_official_act_outbox o USING (contest_id,revision)
WHERE s.snapshot->'acts' @> %s AND NOT EXISTS (
    SELECT 1 FROM public.dentro_iaia_official_act_snapshot newer
    WHERE newer.contest_id=s.contest_id AND newer.revision>s.revision)
ORDER BY s.contest_id,s.revision DESC LIMIT 2"""


def _lifecycle_parent(row, source):
    contest, snapshot, envelope, checksum = row
    validate_envelope(envelope)
    if (envelope_digest(envelope) != checksum or public_snapshot(snapshot) != envelope['payload']
            or str(contest) != snapshot['contest_id']):
        raise ValueError('Lifecycle opening does not match its committed public snapshot')
    openings = [act for act in snapshot['acts'] if act['identity']['kind'] == 'edital'
                and act['lifecycle'] == 'edital_published']
    corrections = [act for act in openings if 'corrects_dou_locator' in act['facts']]
    effective = corrections or openings
    if len(effective) != 1 or any(effective[0]['source'][key] != value for key,value in source.items()):
        return {'status': 'held', 'reason': 'opening_proof_inactive_or_ambiguous'}
    return {'status': 'resolved', 'contest_id': str(contest), 'opening_identity': effective[0]['identity']}


def resolve_reviewed_parent(connection, opening_url, opening_digest):
    """Return an existing, current reviewed opening, or an explicit reason to hold."""
    boundary(connection)
    source_url(opening_url)
    if not isinstance(opening_digest, str) or not re.fullmatch('[a-f0-9]{64}', opening_digest):
        raise ValueError('Exact opening PDF SHA-256 required')
    source = {'url': opening_url, 'document_digest': opening_digest}
    with connection.transaction():
        matches = connection.execute(_LEGACY, (opening_url, opening_digest, opening_digest)).fetchall()
        live = connection.execute(_LIFECYCLE, (Jsonb([{'source': source, 'identity': {'kind': 'edital'},
                                                     'lifecycle': 'edital_published'}]),)).fetchall()
    if len({row[0] for row in (*matches, *live)}) > 1 or len(matches) > 1:
        return {'status': 'held', 'reason': 'opening_binding_ambiguous'}
    if live:
        return _lifecycle_parent(live[0], source)
    if not matches:
        return {'status': 'held', 'reason': 'opening_not_bound'}
    contest, proof, issuer = matches[0]
    current = read_opening_act(connection, contest, proof, issuer_binding_id=issuer)
    if current['status'] != 'assigned':
        return {'status': 'held', 'reason': current.get('reason', 'opening_proof_unavailable')}
    if current['observation']['source']['document_digest'] != opening_digest:
        return {'status': 'held', 'reason': 'opening_proof_document_changed'}
    return {'status': 'resolved', 'contest_id': str(contest), 'opening_act_id': current['act_id'],
            'proof_id': proof, 'opening_identifier': current['observation']['identity']['number']}


def main():
    """Verify retained opening evidence and optionally queue its reviewed notices."""
    from rebuild.institutions.sync import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True)
    parser.add_argument('--pdf', type=Path, required=True)
    parser.add_argument('--handoff', type=Path)
    parser.add_argument('--policy', type=Path)
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--reviewed-ongoing-source')
    args = parser.parse_args()
    if (args.handoff is None) != (args.policy is None):
        parser.error('Supply the handoff directory and source policy together')
    if (args.publish and args.handoff is None
            or (args.reviewed_ongoing_source or args.dry_run) and not args.publish):
        parser.error('Publishing requires replayed handoff evidence and explicit legacy status review')
    with args.pdf.open('rb') as source:
        raw = source.read(MAX_REVIEWED_PDF_BYTES + 1)
    if len(raw) > MAX_REVIEWED_PDF_BYTES:
        parser.error('Opening PDF size exceeds the verification boundary')
    if not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-1024:]:
        parser.error('Complete opening PDF required')
    with connect() as connection:
        if args.handoff is None:
            result = resolve_reviewed_parent(connection, args.url, digest(raw))
        else:
            from rebuild.catalog.notice_handoff_links import verify_retained_handoff

            result = verify_retained_handoff(connection, args.handoff, args.policy, args.url, raw)
        if args.publish:
            from rebuild.catalog.notice_delivery import publish_reviewed_notices

            result = publish_reviewed_notices(connection, result, args.url, digest(raw),
                                              allow_initial=args.reviewed_ongoing_source, dry_run=args.dry_run)
        print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
