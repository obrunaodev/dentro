"""Read one validated page of an exact official attachment across the service boundary."""

from hashlib import sha256
import os
import re

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from rebuild.catalog.catalog_browse import official_catalog_scope, preview_enabled
from rebuild.catalog.database import connect
from rebuild.catalog import official_documents as documents
from rebuild.catalog import official_archive
from rebuild.catalog.lifecycle_preferences import preference_match
from rebuild.catalog.lifecycle_wire import validate_payload
from rebuild.accounts import private_http, private_transport
from rebuild.accounts.router import response
from rebuild.accounts.store import Denied
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.delivery.contract import ContractError, DIGEST, UUID, digest

PATH = '/transfer/v1/official-page'
_REQUEST = {'contest': UUID, 'act': DIGEST, 'digest': DIGEST, 'page': ('int', 1, 2000)}
_RESULT = {'state': ('enum', 'unavailable', 'pending', 'blank', 'indexed'),
           'total': ('int', 0, 2000), 'sha256': DIGEST}
_MEDIA = 'application/octet-stream'
router = APIRouter()
iaia_router = APIRouter()

_CATALOG = """SELECT r.payload,r.payload_digest,
    a.state, lane.blocked_through<=lane.cursor AND inbox.sequence<=lane.cursor
    FROM public.dentro_app_official_lifecycle_revision r
    LEFT JOIN public.dentro_app_official_availability a USING (contest_id)
    LEFT JOIN public.dentro_app_transfer_inbox inbox ON inbox.message_id=r.message_id
    LEFT JOIN public.dentro_app_transfer_lane lane ON lane.stream='iaia-events'
    WHERE r.contest_id=%s ORDER BY r.revision DESC LIMIT 1"""

def _act(snapshot, key):
    return next((act for act in snapshot['acts'] if act_key(act['identity']) == key), None)


def _page(connection, request):
    act = documents.current_act(connection, request)
    document = documents.select_document(connection, request['contest'], act) if act else None
    if document is None:
        return 'unavailable', 0, b''
    return documents.page_text(connection, document['digest'], request['page'])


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


def reader_enabled():
    """Expose the browser entry point when the local preview and reader are enabled."""
    return preview_enabled() and os.getenv('ENABLE_OFFICIAL_PAGE_READER') == '1'


def authorized_snapshot(request, contest):
    """Resolve the current signed catalog record visible to this browser session."""
    if not reader_enabled() or not re.fullmatch(UUID[3], contest):
        return None, response({'error': 'document_unavailable'}, 404)
    with connect('vps') as connection:
        preferences, territories, scope = official_catalog_scope(connection, request)
        row = connection.execute(_CATALOG, (contest,)).fetchone()
    if row is None or not row[3] or row[2] == 'withheld':
        return None, response({'error': 'document_unavailable'}, 404)
    snapshot, checksum, _, _ = row
    validate_payload(snapshot)
    if snapshot['contest_id'] != contest or digest(snapshot) != checksum:
        return None, response({'error': 'document_unavailable'}, 503)
    match, _ = preference_match(snapshot, preferences, territories=territories,
                                all_areas=territories is not None, nationwide=scope == 'nationwide')
    if match == 'excluded':
        return None, response({'error': 'document_unavailable'}, 404)
    return snapshot, None


def _retained(request, contest, key, operation, attachment, page, version='', *, revision=None):
    if (not re.fullmatch(DIGEST[3], key) or any(value and not re.fullmatch(DIGEST[3],value) for value in (attachment, version))
            or not 1 <= page <= (10000 if operation == 'attachments' else 2000)):
        return response({'error': 'invalid_document'}, 400)
    try:
        snapshot, error = authorized_snapshot(request, contest)
        if error is not None:
            return error
        if revision is not None and snapshot['revision'] != revision:
            return response({'error': 'document_changed'}, 409)
        if operation == 'executor' and any('organizer' in act['facts'] for act in snapshot['acts']):
            return response({'executor': None})
        act = _act(snapshot, key)
        if not act or not documents.readable(act):
            return response({'error': 'document_unavailable'}, 404)
        query = {'contest': contest, 'revision': snapshot['revision'], 'act': key, 'digest': act['source']['document_digest'],
                 'locator': digest(act['source']), 'attachment': attachment, 'page': page, 'version': version}
        result = official_archive.receive(operation, query)
        if result is None:
            if operation == 'page':
                return response({'state': 'unavailable', 'total': 0, 'original_available': False, 'text': '', 'page': page,
                                 'identifier': act['identity']['identifier'], 'source_url': act['source']['url']})
            return response({'error': 'document_unavailable'}, 404)
        return result if operation == 'original' else response(result)
    except Denied:
        return response({'error': 'document_unavailable'}, 403)
    except (KeyError, ValueError, *private_http.TRANSIENT):
        return response({'error': 'reader_unavailable'}, 503)


@router.get('/api/catalog/document/{contest}/{key}')
def official_document(request: Request, contest: str, key: str, page: int = 1, attachment: str = '', version: str = ''):
    """Read one validated page of an exact retained official file."""
    return _retained(request, contest, key, 'page', attachment, page, version)


@router.get('/api/catalog/document/{contest}/{key}/attachments')
def official_attachments(request: Request, contest: str, key: str, page: int = 1):
    """List current retained event attachments under the verified opening."""
    return _retained(request, contest, key, 'attachments', '', page)


@router.get('/api/catalog/document/{contest}/{key}/executor')
def official_executor(request: Request, contest: str, key: str, revision: int | None = None):
    """Read the executor and its event verified from this exact opening."""
    return _retained(request, contest, key, 'executor', '', 1, revision=revision)


@router.get('/api/catalog/document/{contest}/{key}/original')
def official_original(request: Request, contest: str, key: str, attachment: str = '', version: str = ''):
    """Download complete original bytes verified against the official contest evidence."""
    return _retained(request, contest, key, 'original', attachment, 1, version)


iaia_router.include_router(official_archive.router)
