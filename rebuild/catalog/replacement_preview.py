"""Read reviewed public replacement rows through the local authenticated catalog."""

import os

from fastapi import APIRouter, Request

from rebuild.catalog.database import connect
from rebuild.accounts.router import response
from rebuild.accounts.security import COOKIE
from rebuild.accounts.store import identity
from rebuild.catalog.replacement_wire import validate_payload
from rebuild.delivery.contract import ContractError, digest


router = APIRouter()
_LOOKUP = """SELECT COALESCE(lane.blocked_through<=lane.cursor,TRUE),
    checked.contest_id,checked.act_id,checked.offering_id,checked.reference_revision,
    checked.synchronized_at,checked.payload_digest,checked.payload
FROM (VALUES (1)) AS singleton
LEFT JOIN public.dentro_app_transfer_lane lane ON lane.stream='iaia-events'
LEFT JOIN LATERAL (
    SELECT p.contest_id,p.act_id,p.offering_id,p.reference_revision,p.synchronized_at,r.payload_digest,r.payload
    FROM public.dentro_app_official_catalog_projection p
    JOIN public.dentro_app_official_catalog_revision r ON (r.contest_id,r.revision)=(p.contest_id,p.reference_revision)
    JOIN public.dentro_app_transfer_inbox received ON received.message_id=r.message_id
    WHERE p.withdrawal_revision IS NULL AND r.payload->>'variant'='reviewed_replacement'
      AND received.sequence<=lane.cursor
      AND (r.payload#>>'{replacement,authority_expires_at}')::timestamptz>statement_timestamp()
    ORDER BY p.offering_id LIMIT 30
) AS checked ON TRUE
"""


def _present(row):
    _, contest, opening, offering, revision, synchronized, checksum, payload = row
    validate_payload(payload)
    scope = {'kind':'offering','act_id':str(opening),'offering_id':str(offering)}
    if (payload['contest_id'],payload['effective_scope'],payload['revision'],digest(payload)) != (
            str(contest),scope,revision,checksum):
        raise ContractError('Replacement reference differs from its synchronized projection')
    return {**payload['replacement'],'revision':revision,'synchronized_at':synchronized.isoformat()}


@router.get('/api/catalog/reviewed')
def reviewed_replacements(request: Request):
    """List one bounded page of audited replacement rows for the isolated preview."""
    if os.environ.get('APP_MODE')!='local' or os.environ.get('ENABLE_REVIEWED_REPLACEMENT_PREVIEW')!='1':
        return response({'error':'reviewed_catalog_unavailable'},404)
    if request.scope.get('query_string')!=b'':
        return response({'error':'invalid_reviewed_catalog_query'},400)
    with connect('vps') as connection:
        identity(connection,request.cookies.get(COOKIE))
        rows = connection.execute(_LOOKUP).fetchall()
    if not rows[0][0]:
        return response({'error':'catalog_sync_pending'},503)
    try:
        return response({'items':[_present(row) for row in rows if row[1] is not None]})
    except ContractError:
        return response({'error':'reviewed_catalog_invalid'},503)
