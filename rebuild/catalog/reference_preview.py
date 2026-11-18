"""Read one verified historical reference in the authenticated local preview."""

import os

from fastapi import APIRouter, Request

from database import connect
from official_wire import validate_payload
from rebuild.accounts.router import response
from rebuild.accounts.security import COOKIE
from rebuild.accounts.store import identity
from wire import ContractError, UUID, check, digest


router = APIRouter()
_LOOKUP = '''SELECT CASE WHEN lane.blocked_through > lane.cursor THEN FALSE
                        WHEN r.message_id IS NULL THEN TRUE
                        ELSE COALESCE(inbox.sequence <= lane.cursor,FALSE) END,
    p.contest_id, p.act_id, p.reference_revision, p.synchronized_at, r.payload_digest, r.payload
FROM (VALUES (1)) AS singleton
LEFT JOIN public.dentro_app_transfer_lane lane ON lane.stream='iaia-events'
LEFT JOIN public.dentro_app_official_catalog_projection p
  ON p.offering_id=%s AND p.withdrawal_revision IS NULL
LEFT JOIN public.dentro_app_official_catalog_revision r
  ON (r.contest_id,r.revision)=(p.contest_id,p.reference_revision)
 AND r.payload->>'variant'='reference'
LEFT JOIN public.dentro_app_transfer_inbox inbox ON inbox.message_id=r.message_id'''


def _present(row, offering_id):
    _, contest, act, revision, synchronized_at, fingerprint, payload = row
    validate_payload(payload)
    scope = {'kind': 'offering', 'act_id': str(act), 'offering_id': offering_id}
    if (payload['variant'] != 'reference' or payload['contest_id'] != str(contest)
            or payload['revision'] != revision or payload['effective_scope'] != scope
            or digest(payload) != fingerprint):
        raise ContractError('Historical reference does not match the stored projection')

    source, opening, offering = payload['source'], payload['opening'], payload['offering']
    return {'kind': 'historical_reference', 'offering_id': offering_id, 'contest_id': str(contest),
            'revision': revision, 'synchronized_at': synchronized_at.isoformat(),
            'source_checked_at': payload['source_checked_at'], 'selection_eligible': False,
            'opening': {key: opening[key] for key in ('number', 'signed_on')},
            'offering': {key: offering[key] for key in ('code', 'title', 'area', 'specialty')},
            'source': {key: source[key] for key in ('published_on', 'section', 'printed_page', 'source_url')}}


@router.get('/api/catalog/references/{offering_id}')
def historical_reference(request: Request, offering_id: str):
    """Serve the exact synchronized offering while its local reference remains available."""
    if os.environ.get('APP_MODE') != 'local' or os.environ.get('ENABLE_OFFICIAL_REFERENCE_PREVIEW') != '1':
        return response({'error': 'reference_unavailable'}, 404)
    try:
        check(offering_id, UUID)
    except ContractError:
        return response({'error': 'invalid_reference'}, 400)
    if request.scope.get('query_string') != b'':
        return response({'error': 'invalid_reference'}, 400)
    with connect('vps') as connection:
        identity(connection, request.cookies.get(COOKIE))
        row = connection.execute(_LOOKUP, (offering_id,)).fetchone()
    # The lane and projected row must come from one snapshot, including during receipt commit.
    if not row[0]:
        return response({'error': 'catalog_sync_pending'}, 503)
    if row[1] is None or row[6] is None:
        return response({'error': 'reference_unavailable'}, 404)
    try:
        view = _present(row, offering_id)
    except ContractError:
        return response({'error': 'reference_invalid'}, 503)
    return response(view)
