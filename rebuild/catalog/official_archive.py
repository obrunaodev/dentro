"""Transfer retained public files and validated archive receipts across the service boundary."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryFile

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from rebuild.catalog.database import connect
from rebuild.catalog import official_documents as documents
from rebuild.catalog.opening_executor import opening_executor
from rebuild.accounts import private_http, private_transport
from rebuild.accounts.store import Denied
from rebuild.transport.spool import CHUNK_BYTES, MAX_REVIEWED_PDF_BYTES
from rebuild.evidence.storage import PublicStorage, StorageError
from rebuild.delivery.contract import ContractError, DIGEST, REV, UUID, canonical

router = APIRouter()
_PREFIX = '/transfer/v1/official-documents/'
_OPERATIONS = ('original','attachments','page','executor')
_OPTIONAL_DIGEST = ('str',0,64,r'(?:[a-f0-9]{64})?')
_REQUEST = {'contest': UUID, 'revision': REV, 'act': DIGEST, 'digest': DIGEST, 'locator': DIGEST,
            'attachment': _OPTIONAL_DIGEST, 'version': _OPTIONAL_DIGEST, 'page': ('int',1,10000)}
_RESULT = {'format': ('enum','bin','pdf','html','json','missing'), 'sha256': DIGEST,
           'binding': ('enum','direct','opening_pdf','gazette_article')}
_MEDIA = 'application/octet-stream'
_JSON_LIMIT = 2 * 1024 * 1024


def _stream(file, size, headers):
    def chunks():
        with file:
            while chunk := file.read(CHUNK_BYTES):
                yield chunk
    return StreamingResponse(chunks(), media_type=_MEDIA, headers={
        'Content-Length': str(size), 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', **headers},
        background=BackgroundTask(file.close))


def _resolve(connection, operation, query):
    act = documents.current_act(connection, query)
    if act is None:
        return None
    if operation == 'executor':
        return {'executor': opening_executor(connection, query['contest'], act)}
    selected = documents.select_document(connection, query['contest'], act, query['attachment'], version=query.get('version',''))
    if operation == 'attachments':
        rows = documents.attachment_page(connection, query['contest'], act, query['page'])
        return {'original_available': selected is not None, 'attachments': [
            {k: row[k] for k in ('id','title','source_url','format','verification')} for row in rows[:documents.PAGE_SIZE]],
            'next_page': query['page'] + 1 if len(rows) > documents.PAGE_SIZE else None}
    if selected is None or operation == 'original':
        return selected
    state, total, body = documents.page_text(connection, selected['digest'], query['page'])
    return {'state': state, 'total': total, 'original_available': True, 'version': selected['digest'], 'text': body.decode('utf-8'), 'page': query['page'],
            'identifier': selected['title'] or act['identity']['identifier'], 'source_url': selected['source_url'],
            'verification': selected['verification'], 'source_scope': 'event_attachment' if selected['via_event'] else 'signed_publication'}


def _original(document, headers):
    storage = PublicStorage(Path(os.environ['S3_PUBLIC_CREDENTIAL_FILE']), endpoint=os.environ['S3_PUBLIC_ENDPOINT'],
                            bucket=os.environ['S3_PUBLIC_BUCKET'])
    out = TemporaryFile()
    try:
        storage.read_into(document['digest'], document['size'], out)
        prefix = out.read(256).removeprefix(b'\xef\xbb\xbf').lstrip().lower()
        form = 'pdf' if prefix.startswith(b'%pdf-') else 'bin'
        if prefix.startswith((b'<!doctype html',b'<html')):
            form = 'html'
        out.seek(0)
        return _stream(out, document['size'], headers(form, document['digest']))
    except BaseException:
        out.close()
        raise


def _serve(path, operation, raw):
    transport = private_transport.Transport()
    query = private_transport.verify(path, raw, _REQUEST, transport.key('official-page-request'))
    with connect('iaia') as connection:
        connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        selected = _resolve(connection, operation, query)

    def headers(form, checksum):
        binding = selected.get('proof_role','direct') if operation == 'original' and selected else 'direct'
        signed = private_transport.sign(path, {'format': form, 'sha256': checksum, 'binding': binding}, _RESULT,
                                        transport.key('official-page-response'), request=raw)
        return {'X-Dentro-Document': signed.decode('ascii'), 'Cache-Control': 'no-store'}

    if selected is not None and operation == 'original':
        return _original(selected, headers)
    data = b'' if selected is None else canonical(selected)
    if len(data) > _JSON_LIMIT:
        raise ValueError('Archive metadata exceeds wire budget')
    return Response(data, media_type=_MEDIA,
                    headers=headers('missing' if selected is None else 'json', sha256(data).hexdigest()))


@router.post(_PREFIX + '{operation}')
async def transfer(request: Request, operation: str):
    """Resolve a signed official document operation without contacting its publisher."""
    if operation not in _OPERATIONS:
        return Response(status_code=404)
    path = _PREFIX + operation
    try:
        raw = await private_http.read_wire(request, path)
        return await run_in_threadpool(_serve, path, operation, raw)
    except (ContractError, Denied, ClientDisconnect, *private_http.TRANSIENT) as error:
        return private_http.wire_error(error)
    except (KeyError, ValueError, StorageError):
        return Response(status_code=503, headers={'Cache-Control': 'no-store'})


def receive(operation, query):
    """Verify the peer's request-bound proof and every byte before exposing the response."""
    path, transport = _PREFIX + operation, private_transport.Transport()
    raw = private_transport.sign(path, query, _REQUEST, transport.key('official-page-request'))
    with ExitStack() as resources:
        with transport.peer.exchange(path, raw, {'Content-Type': 'application/json'}, 24) as reply:
            proofs = reply.headers.get_all('X-Dentro-Document', [])
            if len(proofs) != 1:
                raise ContractError('Missing official archive proof')
            proof = private_transport.verify(path, proofs[0].encode('ascii'), _RESULT,
                                             transport.key('official-page-response'), request=raw)
            form, checksum = proof['format'], proof['sha256']
            if form == 'missing':
                if reply.headers.get_all('Content-Length') != ['0'] or checksum != sha256(b'').hexdigest():
                    raise ContractError('Invalid empty original')
                return None
            if operation != 'original':
                size = private_transport.framed_length(reply, _MEDIA, _JSON_LIMIT)
                data = reply.read(size)
                if form != 'json' or len(data) != size or sha256(data).hexdigest() != checksum:
                    raise ContractError('Invalid archive metadata')
                return json.loads(data)
            if (form not in ('pdf','html','bin')
                    or (proof['binding'] == 'direct' and not query['attachment'] and checksum != query['digest'])
                    or (proof['binding'] == 'opening_pdf' and form != 'pdf')
                    or (proof['binding'] == 'gazette_article' and form != 'html')
                    or (query['version'] and checksum != query['version'])):
                raise ContractError('Unexpected original')
            size = private_transport.framed_length(reply, _MEDIA, MAX_REVIEWED_PDF_BYTES)
            out = resources.enter_context(TemporaryFile())
            private_transport.copy_verified(reply, out, size, checksum)
        # Closing the peer also checks its time budget. Hand off the spool only after
        # that succeeds so a slow connection cannot leave a temporary descriptor behind.
        result = _stream(out, size, {'Content-Disposition': f'attachment; filename="documento-{checksum}.{form}"',
                                     'Vary': 'Cookie'})
        resources.pop_all()
        return result
