"""Read one validated page of an exact official attachment across the service boundary."""

from hashlib import sha256
import os
import re

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from catalog_browse import catalog_preferences, preview_enabled
from database import connect
from lifecycle_preferences import preference_match
from lifecycle_wire import validate_payload
from rebuild.accounts import private_http, private_transport
from rebuild.accounts.router import response
from rebuild.accounts.store import Denied
from rebuild.events.act_snapshots_evidence import act_key
from wire import ContractError, DIGEST, UUID, digest

PATH = '/transfer/v1/official-page'
_REQUEST = {'contest': UUID, 'act': DIGEST, 'digest': DIGEST, 'page': ('int', 1, 2000)}
_RESULT = {'state': ('enum', 'unavailable', 'pending', 'blank', 'indexed'),
           'total': ('int', 0, 2000), 'sha256': DIGEST}
_MEDIA = 'application/octet-stream'
_LIMIT = 1048576
router = APIRouter()
iaia_router = APIRouter()

_CATALOG = """SELECT r.payload,r.payload_digest,
    a.state, lane.blocked_through<=lane.cursor AND inbox.sequence<=lane.cursor
    FROM public.dentro_app_official_lifecycle_revision r
    LEFT JOIN public.dentro_app_official_availability a USING (contest_id)
    LEFT JOIN public.dentro_app_transfer_inbox inbox ON inbox.message_id=r.message_id
    LEFT JOIN public.dentro_app_transfer_lane lane ON lane.stream='iaia-events'
    WHERE r.contest_id=%s ORDER BY r.revision DESC LIMIT 1"""

# Require the current official act and the same bytes in the latest inventory observation.
# Gazette origins can contain other acts, so only resolved event attachments qualify here.
_PAGE = """WITH current_attachment AS (
    SELECT item.state,item.content_digest
    FROM public.dentro_iaia_dossier_queue q
    JOIN public.dentro_iaia_dossier_inventory_attachment item
      USING (contest_id,generation)
    WHERE q.contest_id=%s AND q.state='event_resolved' AND item.source_url=%s AND item.observation=(
        SELECT max(scan.observation) FROM public.dentro_iaia_dossier_inventory_scan scan
        WHERE scan.contest_id=q.contest_id AND scan.generation=q.generation)
)
SELECT d.unit_count,u.state,
    CASE WHEN u.state='indexed' AND u.decision->'literal_verified'='true'::jsonb THEN u.text_content END
FROM public.dentro_iaia_dossier_extraction_document d
LEFT JOIN public.dentro_iaia_dossier_extraction_unit u ON u.content_digest=d.content_digest AND u.unit=%s
WHERE d.content_digest=%s AND d.format='pdf'
    AND EXISTS (SELECT FROM current_attachment WHERE state='acquired' AND content_digest=d.content_digest)
    AND NOT EXISTS (SELECT FROM current_attachment WHERE state<>'acquired' OR content_digest<>d.content_digest)"""


def _act(snapshot, key):
    return next((act for act in snapshot['acts'] if act_key(act['identity']) == key), None)


def _page(connection, request):
    row = connection.execute("""SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
        WHERE contest_id=%s ORDER BY revision DESC LIMIT 1""", (request['contest'],)).fetchone()
    act = _act(row[0], request['act']) if row else None
    if (act is None or act['lifecycle'] != 'edital_published'
            or act['source']['document_digest'] != request['digest']):
        return 'unavailable', 0, b''
    row = connection.execute(_PAGE, (request['contest'], act['source']['url'],
                                     request['page'], request['digest'])).fetchone()
    if row is None:
        return 'unavailable', 0, b''
    total, state, text = row
    if text is not None:
        return 'indexed', total, text.encode('utf-8')
    return ('blank' if state == 'blank' else 'pending'), total or 0, b''


def _serve(raw):
    transport = private_transport.Transport()
    query = private_transport.verify(PATH, raw, _REQUEST, transport.key('official-page-request'))
    with connect('iaia') as connection:
        connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        state, total, body = _page(connection, query)
    metadata = {'state': state, 'total': total, 'sha256': sha256(body).hexdigest()}
    signed = private_transport.sign(PATH, metadata, _RESULT, transport.key('official-page-response'), request=raw)
    return Response(body, media_type=_MEDIA, headers={'X-Dentro-Page': signed.decode('ascii'), 'Cache-Control': 'no-store'})


@iaia_router.post(PATH)
async def official_page_transfer(request: Request):
    """Return a single authorized page with signed metadata bound to the request."""
    try:
        raw = await private_http.read_wire(request, PATH)
        return await run_in_threadpool(_serve, raw)
    except (Denied, ContractError, ClientDisconnect, *private_http.TRANSIENT) as error:
        return private_http.wire_error(error)
    except (KeyError, ValueError):
        return Response(status_code=503, headers={'Cache-Control': 'no-store'})


def _read_remote(query):
    transport = private_transport.Transport()
    raw = private_transport.sign(PATH, query, _REQUEST, transport.key('official-page-request'))
    with transport.peer.exchange(PATH, raw, {'Content-Type': 'application/json'}, 5) as reply:
        signed = reply.headers.get_all('X-Dentro-Page', [])
        if len(signed) != 1:
            raise ContractError('Missing page proof')
        metadata = private_transport.verify(PATH, signed[0].encode('ascii'), _RESULT,
                                            transport.key('official-page-response'), request=raw)
        if metadata['state'] == 'indexed':
            size = private_transport.framed_length(reply, _MEDIA, _LIMIT)
            body = reply.read(size)
            if len(body) != size:
                raise ContractError('Incomplete page')
        else:
            if reply.headers.get_all('Content-Length') != ['0']:
                raise ContractError('Unexpected page content')
            body = b''
        if sha256(body).hexdigest() != metadata['sha256']:
            raise ContractError('Page digest does not match')
    return {'state': metadata['state'], 'total': metadata['total'], 'text': body.decode('utf-8')}


def reader_enabled():
    """Expose the browser entry point when the local preview and reader are enabled."""
    return preview_enabled() and os.getenv('ENABLE_OFFICIAL_PAGE_READER') == '1'


@router.get('/api/catalog/document/{contest}/{key}')
def official_document(request: Request, contest: str, key: str, page: int = 1):
    """Resolve a catalog act and read its current validated page without an iaia DB login."""
    if not reader_enabled():
        return response({'error': 'reader_unavailable'}, 404)
    if not re.fullmatch(UUID[3], contest) or not re.fullmatch(DIGEST[3], key) or not 1 <= page <= 2000:
        return response({'error': 'invalid_page'}, 400)
    with connect('vps') as connection:
        preferences, territories = catalog_preferences(connection, request)
        row = connection.execute(_CATALOG, (contest,)).fetchone()
    if row is None or not row[3] or row[2] == 'withheld':
        return response({'error': 'document_unavailable'}, 404)
    snapshot, checksum, _, _ = row
    validate_payload(snapshot)
    if digest(snapshot) != checksum:
        return response({'error': 'document_unavailable'}, 503)
    match, _ = preference_match(snapshot, preferences, territories=territories,
                                all_areas=territories is not None)
    act = _act(snapshot, key)
    if match == 'excluded' or act is None or act['lifecycle'] != 'edital_published':
        return response({'error': 'document_unavailable'}, 404)
    try:
        result = _read_remote({'contest': contest, 'act': key, 'digest': act['source']['document_digest'], 'page': page})
    except (Denied, KeyError, ValueError, *private_http.TRANSIENT):
        return response({'error': 'reader_unavailable'}, 503)
    return response({**result, 'page': page, 'identifier': act['identity']['identifier'],
                     'source_url': act['source']['url']})
