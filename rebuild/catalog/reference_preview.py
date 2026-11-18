"""Read verified historical references in the authenticated local preview."""

import os

from fastapi import APIRouter, Request

from database import connect
from official_wire import MULTIPAGE_VERSION, validate_reference_payload
from rebuild.accounts.router import response
from rebuild.accounts.security import COOKIE
from rebuild.accounts.store import identity
from wire import ContractError, UUID, check, digest


router = APIRouter()
_FIRST_OFFERING = '00000000-0000-0000-0000-000000000000'
_LOOKUP = '''SELECT CASE WHEN lane.blocked_through > lane.cursor THEN FALSE
                        WHEN checked.offering_id IS NULL THEN TRUE
                        ELSE COALESCE(checked.sequence <= lane.cursor,FALSE) END,
    checked.contest_id, checked.act_id, checked.offering_id, checked.reference_revision,
    checked.synchronized_at, checked.payload_digest, checked.payload, checked.schema_version
FROM (VALUES (1)) AS singleton
LEFT JOIN public.dentro_app_transfer_lane lane ON lane.stream='iaia-events'
LEFT JOIN LATERAL (
    SELECT p.contest_id, p.act_id, p.offering_id, p.reference_revision, p.synchronized_at,
           r.payload_digest, r.payload, inbox.sequence, inbox.ack->>'schema_version' AS schema_version
    FROM public.dentro_app_official_catalog_projection p
    JOIN public.dentro_app_official_catalog_revision r
      ON (r.contest_id,r.revision)=(p.contest_id,p.reference_revision)
    LEFT JOIN public.dentro_app_transfer_inbox inbox ON inbox.message_id=r.message_id
    WHERE p.withdrawal_revision IS NULL AND r.payload->>'variant'='reference' AND {predicate}
    ORDER BY p.offering_id LIMIT %s
) checked ON TRUE
ORDER BY checked.offering_id'''
_EXACT = _LOOKUP.format(predicate='p.offering_id=%s')
_PAGE = _LOOKUP.format(predicate='p.offering_id>%s')


def _preview_enabled():
    return os.environ.get('APP_MODE') == 'local' and os.environ.get('ENABLE_OFFICIAL_REFERENCE_PREVIEW') == '1'


def _present(row):
    _, contest, act, offering_id, revision, synchronized_at, fingerprint, payload, version = row
    offering_id = str(offering_id)
    validate_reference_payload(payload,version)
    scope = {'kind': 'offering', 'act_id': str(act), 'offering_id': offering_id}
    if (payload['variant'] != 'reference' or payload['contest_id'] != str(contest)
            or payload['revision'] != revision or payload['effective_scope'] != scope
            or digest(payload) != fingerprint):
        raise ContractError('Historical reference does not match the stored projection')

    source, opening, offering = payload['source'], payload['opening'], payload['offering']
    opening_view = {key: opening[key] for key in ('number', 'signed_on')}
    if version == MULTIPAGE_VERSION:
        opening_view['edition_year'] = opening['edition_year']
        source_view = {key: source[key] for key in ('kind', 'publication_id', 'published_on', 'source_url', 'page_count')}
        source_view.update(opening_page=opening['proof']['physical_page'], offering_page=offering['proof']['physical_page'])
    else:
        source_view = {key: source[key] for key in ('published_on', 'section', 'printed_page', 'source_url')}
    return {'kind': 'historical_reference', 'offering_id': offering_id, 'contest_id': str(contest),
            'revision': revision, 'synchronized_at': synchronized_at.isoformat(),
            'source_checked_at': payload['source_checked_at'], 'selection_eligible': False,
            'opening': opening_view,
            'offering': {key: offering[key] for key in ('code', 'title', 'area', 'specialty')},
            'source': source_view}


@router.get('/api/catalog/references')
def historical_references(request: Request):
    """List one bounded page from the current historical-reference projection."""
    if not _preview_enabled():
        return response({'error': 'reference_unavailable'}, 404)
    with connect('vps') as connection:
        identity(connection, request.cookies.get(COOKIE))
        try:
            after, limit = _page_parameters(request.query_params)
        except ContractError:
            return response({'error': 'invalid_page'}, 400)
        # Read the receipt lane and the entire page in one statement snapshot.
        rows = connection.execute(_PAGE, (after, limit + 1)).fetchall()
    if not all(row[0] for row in rows):
        return response({'error': 'catalog_sync_pending'}, 503)
    try:
        items = [_present(row) for row in rows if row[1] is not None]
    except ContractError:
        return response({'error': 'reference_invalid'}, 503)
    cursor = items[limit - 1]['offering_id'] if len(items) > limit else None
    return response({'items': items[:limit], 'next_cursor': cursor, 'limit': limit})


def _page_parameters(query):
    if len(query.multi_items()) != len(query) or set(query) - {'after', 'limit'}:
        raise ContractError('Unexpected historical page parameter')
    if 'after' in query:
        check(query['after'], UUID)
    limit_text = query.get('limit', '30')
    check(limit_text, ('str', 1, 3, r'[0-9]+'))
    limit = int(limit_text)
    check(limit, ('int', 1, 100))
    return query.get('after', _FIRST_OFFERING), limit


@router.get('/api/catalog/references/{offering_id}')
def historical_reference(request: Request, offering_id: str):
    """Serve the exact synchronized offering while its local reference remains available."""
    if not _preview_enabled():
        return response({'error': 'reference_unavailable'}, 404)
    try:
        check(offering_id, UUID)
    except ContractError:
        return response({'error': 'invalid_reference'}, 400)
    if request.scope.get('query_string') != b'':
        return response({'error': 'invalid_reference'}, 400)
    with connect('vps') as connection:
        identity(connection, request.cookies.get(COOKIE))
        row = connection.execute(_EXACT, (offering_id, 1)).fetchone()
    # The lane and projected row must come from one snapshot, including during receipt commit.
    if not row[0]:
        return response({'error': 'catalog_sync_pending'}, 503)
    if row[1] is None:
        return response({'error': 'reference_unavailable'}, 404)
    try:
        view = _present(row)
    except ContractError:
        return response({'error': 'reference_invalid'}, 503)
    return response(view)
