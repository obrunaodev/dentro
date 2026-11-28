"""Mount owner-only private browser operations and the VPS machine callbacks."""
import asyncio
from functools import partial
import os
from tempfile import TemporaryFile
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from rebuild.delivery.contract import ContractError

from rebuild.accounts import ingest_authority, private_authority, private_delivery, private_gateway, private_http
from rebuild.accounts import private_transport, private_uploads, router as accounts, stage_attestation
from rebuild.accounts import upload_capability as protocol
from rebuild.accounts.security import COOKIE, settings
from rebuild.accounts.store import Conflict, Denied
from rebuild.accounts.work_quota import Limits, QuotaExceeded

router = APIRouter()
UPLOADS = '/api/private/uploads'


class PrivateVps:
    """Run browser orchestration without loading the iaia database or storage credential."""

    def __init__(self):
        self.transport = private_transport.Transport()
        variables = ('ACTIVE_JOBS', 'RETAINED_BYTES', 'REQUEST_IDS', 'UNISSUED_SECONDS')
        self.limits = Limits(*(int(os.environ[f'PRIVATE_UPLOAD_{name}']) for name in variables))
        self.slots = asyncio.Semaphore(2)
        self.purge_cursor = None
        with accounts.connect() as connection:
            connection.execute('SELECT expected_digest,purged_at FROM dentro_app_private_object LIMIT 0')
            connection.execute('SELECT ack FROM dentro_app_command_outbox LIMIT 0')

    def upload(self, token, csrf, upload, file):
        transport = self.transport
        capability = protocol.issue_upload(accounts.connect, token, csrf, upload.handle, upload.command_id,
                                            transport.key('upload-origin'))
        data = {'capability': capability, 'sha256': upload.sha256, 'byte_count': upload.byte_count}
        path = private_gateway.UPLOAD_PATH
        signed = private_transport.sign(path, data, private_gateway.UPLOAD_REQUEST, transport.key('vps-gateway'))
        headers = {'Content-Type': 'application/pdf', 'Content-Length': str(upload.byte_count),
                   'X-Dentro-Private-Request': signed.decode('ascii')}
        with transport.peer.exchange(path, file, headers, private_transport.PDF_UPLOAD_TIMEOUT) as response:
            length = private_transport.framed_length(response, 'application/json', protocol.MAX_BODY)
            raw = response.read(length)
        result = private_transport.verify(path, raw, private_gateway.UPLOAD_RESULT,
                                          transport.key('iaia-reply'), request=signed)
        if result['status'] == 'invalid_pdf':
            with accounts.connect() as connection:
                return private_uploads.fail_upload(connection, token, csrf, upload.ref.object_id)
        stage_attestation.attest_upload(accounts.connect, token, csrf, upload.handle, None,
                                        transport.key('proof-challenge'), transport.key('proof-decision'),
                                        post=transport.peer.post, expected=(upload.sha256, upload.byte_count),
                                        finalize=private_authority.queue_private_ingest)
        with accounts.connect() as connection:
            return private_uploads.resolve_upload(connection, token, upload.ref.object_id, csrf=csrf).summary()

    def download(self, token, upload):
        transport = self.transport
        path = private_gateway.DOWNLOAD_PATH
        signed = private_transport.sign(path, private_gateway.object_request(upload), private_gateway.OBJECT_REQUEST,
                                        transport.key('vps-gateway'))
        file = TemporaryFile()
        try:
            with transport.peer.exchange(path, signed, {'Content-Type': 'application/json'}, private_transport.PDF_TIMEOUT) as response:
                size = private_transport.framed_length(response, 'application/pdf', upload.byte_count)
                if size != upload.byte_count:
                    raise protocol.AuthorityUnavailable
                private_transport.copy_verified(response, file, size, upload.sha256)
            with accounts.connect() as connection, connection.transaction():
                current = private_uploads.resolve_upload(connection, token, upload.ref.object_id)
                if current != upload:
                    raise private_uploads.UploadMissing
                private_authority.authorize_use(connection, upload.ref, 'download')
            return file
        except BaseException:
            file.close()
            raise

    def purge(self):
        with accounts.connect() as connection:
            upload = private_uploads.next_purge(connection, after=self.purge_cursor)
        self.purge_cursor = None if upload is None else upload.command_id
        if upload is None:
            return
        transport, path = self.transport, private_gateway.PURGE_PATH
        signed = private_transport.sign(path, private_gateway.object_request(upload), private_gateway.OBJECT_REQUEST,
                                        transport.key('vps-gateway'))
        raw = transport.peer.post(path, signed)
        private_transport.verify(path, raw, private_gateway.PURGE_RESULT, transport.key('iaia-reply'), request=signed)
        with accounts.connect() as connection:
            private_uploads.confirm_purge(connection, upload)


def _runtime(request):
    runtime = getattr(request.app.state, 'private_uploads', None)
    if runtime is None:
        raise private_uploads.UploadMissing
    return runtime


def _csrf(request):
    if request.headers.getlist('origin') != [settings().origin]:
        raise PermissionError
    return request.headers.get('x-csrf-token', '')


def _error(error):
    errors = ((private_uploads.UploadMissing, 'upload_not_found', 404), (Denied, 'authentication_required', 401),
              (Conflict, 'upload_conflict', 409), (QuotaExceeded, 'upload_quota_exceeded', 429),
              (PermissionError, 'browser_request_denied', 403), (OverflowError, 'request_too_large', 413),
              (TimeoutError, 'request_timeout', 408), (ValueError, 'invalid_upload', 400))
    for kind, code, status in errors:
        if isinstance(error, kind):
            return accounts.response({'error': code}, status)
    return accounts.response({'error': 'private_upload_unavailable'}, 503)


_ERRORS = (private_uploads.UploadMissing, Denied, Conflict, QuotaExceeded, PermissionError,
           OverflowError, ValueError, ClientDisconnect, *private_http.TRANSIENT)


def _database(operation, *args, **keywords):
    with accounts.connect() as connection:
        return operation(connection, *args, **keywords)


@router.get(UPLOADS)
def list_uploads(request: Request):
    """List private upload status for the current browser account."""
    try:
        _runtime(request)
        return accounts.response({'uploads': _database(private_uploads.list_uploads, request.cookies.get(COOKIE))})
    except _ERRORS as error:
        return _error(error)


@router.post(UPLOADS)
async def create_upload(request: Request):
    """Reserve quota and begin one idempotent private upload."""
    try:
        runtime, csrf = _runtime(request), _csrf(request)
        value = await accounts.body(request)
        result = await run_in_threadpool(_database, private_uploads.create_upload, request.cookies.get(COOKIE),
                                         csrf, value, runtime.limits)
        return accounts.response(result)
    except _ERRORS as error:
        return _error(error)


@router.put(UPLOADS + '/{object_id}/content')
async def upload_content(request: Request, object_id: str):
    """Submit exact expected PDF bytes for the live owner's upload."""
    try:
        runtime, token, csrf = _runtime(request), request.cookies.get(COOKIE), _csrf(request)
        upload = await run_in_threadpool(_database, private_uploads.resolve_upload, token, object_id, csrf=csrf)
        if upload.summary()['status'] != 'pending':
            return accounts.response(upload.summary())
        async with runtime.slots:
            with await private_http.spool_request(request, upload.byte_count, upload.sha256) as file:
                try:
                    result = await run_in_threadpool(runtime.upload, token, csrf, upload, file)
                except (Denied, *private_http.TRANSIENT):
                    latest = await run_in_threadpool(_database, private_uploads.resolve_upload, token, object_id, csrf=csrf)
                    result = latest.summary()
                    if result['status'] == 'pending':
                        raise
                return accounts.response(result)
    except _ERRORS as error:
        return _error(error)


@router.get(UPLOADS + '/{object_id}/content')
async def download(request: Request, object_id: str):
    """Serve a verified private PDF as a same-origin owner-only attachment."""
    try:
        runtime, token = _runtime(request), request.cookies.get(COOKIE)
        upload = await run_in_threadpool(_database, private_uploads.resolve_upload, token, object_id)
        if upload.summary()['status'] != 'ready':
            raise private_uploads.UploadMissing
        async with runtime.slots:
            file = await run_in_threadpool(runtime.download, token, upload)
        return private_http.pdf_response(file, upload.byte_count,
                                         attachment="attachment; filename*=UTF-8''" + quote(upload.filename, safe=''))
    except _ERRORS as error:
        return _error(error)


@router.delete(UPLOADS + '/{object_id}')
def delete_upload(request: Request, object_id: str):
    """Withdraw a private upload and schedule its retryable isolated purge."""
    try:
        _runtime(request)
        _database(private_uploads.withdraw_upload, request.cookies.get(COOKIE), _csrf(request), object_id)
        return Response(status_code=204, headers={'Cache-Control': 'no-store', 'Vary': 'Cookie'})
    except _ERRORS as error:
        return _error(error)


@router.post(protocol.VPS[0])
@router.post(ingest_authority.PATH)
@router.post(private_gateway.GATE_PATH)
@router.post(private_delivery.EVENT_PATH + '/{kind}')
async def callbacks(request: Request, kind: str | None = None):
    """Authenticate exact iaia machine operations without browser account authority."""
    try:
        transport = _runtime(request).transport
        path = request.url.path if kind is None else private_delivery.event_route(kind)
        raw = await private_http.read_wire(request, path)
        callbacks = {protocol.VPS[0]: partial(protocol.vps_preflight, 'POST', path, raw, accounts.connect,
                                             transport.key('upload-origin'), transport.key('upload-preflight')),
                     ingest_authority.PATH: partial(ingest_authority.vps_ingest_decision, 'POST', path, raw,
                                                    accounts.connect, transport.key('proof-challenge'),
                                                    transport.key('proof-decision')),
                     private_gateway.GATE_PATH: partial(private_gateway.vps_gate, accounts.connect, transport, raw)}
        operation = callbacks[path] if kind is None else partial(private_delivery.receive_event, accounts.connect,
                                                                transport, kind, raw)
        return private_http.wire_response(await run_in_threadpool(operation))
    except private_uploads.UploadMissing:
        return Response(status_code=404)
    except (ContractError, Denied, ClientDisconnect, *private_http.TRANSIENT) as error:
        return private_http.wire_error(error)
