"""Frame bounded HTTP traffic and avoid exposing private transfer internals."""
import asyncio
from hashlib import sha256
from tempfile import TemporaryFile

import psycopg
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask
from starlette.requests import ClientDisconnect
from rebuild.delivery.contract import ContractError

from rebuild.transport.spool import CHUNK_BYTES

from rebuild.accounts import private_transport, upload_capability as protocol
from rebuild.accounts.store import Denied
from rebuild.accounts.upload_quarantine import QuarantineError
from rebuild.accounts.upload_staging import StageConflict, StageUnavailable

TRANSIENT = (protocol.AuthorityUnavailable, psycopg.Error, QuarantineError, StageConflict,
             StageUnavailable, OSError, TimeoutError)


def matches(request, path):
    """Deny alternate encodings, extra routing data and unexpected request kinds."""
    return (request.scope.get('raw_path') == path.encode('ascii') and not request.scope.get('query_string')
            and request.headers.getlist('content-encoding') in ([], ['identity']))


async def read_wire(request, path):
    """Read a small exact machine JSON body under an absolute deadline."""
    if not matches(request, path) or request.headers.getlist('content-type') != ['application/json']:
        raise Denied
    data = bytearray()
    async with asyncio.timeout(5):
        async for chunk in request.stream():
            if len(chunk) > protocol.MAX_BODY - len(data):
                raise Denied
            data.extend(chunk)
    return bytes(data)


async def spool_request(request, size, checksum):
    """Spool the exact expected PDF bytes and verify length and digest before use."""
    if (request.headers.getlist('content-type') != ['application/pdf']
            or request.headers.getlist('content-length') != [str(size)]
            or request.headers.getlist('content-encoding') not in ([], ['identity'])
            or 'transfer-encoding' in request.headers):
        raise ContractError('Unexpected PDF request framing')
    file = TemporaryFile()
    try:
        left, hasher = size, sha256()
        async with asyncio.timeout(private_transport.PDF_BODY_TIMEOUT):
            async for chunk in request.stream():
                if len(chunk) > left:
                    raise ContractError('Unexpected PDF request length')
                file.write(chunk)
                hasher.update(chunk)
                left -= len(chunk)
        if left or hasher.hexdigest() != checksum:
            raise ContractError('The PDF differs from its declared digest or length')
        file.seek(0)
        return file
    except BaseException:
        file.close()
        raise


def _chunks(file):
    with file:
        while chunk := file.read(CHUNK_BYTES):
            yield chunk


def pdf_response(file, size, *, attachment=None):
    """Stream verified bytes without caching or inline PDF rendering."""
    headers = {'Content-Length': str(size), 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
    if attachment is not None:
        headers.update({'Content-Disposition': attachment, 'Vary': 'Cookie'})
    return StreamingResponse(_chunks(file), headers=headers, media_type='application/pdf',
                             background=BackgroundTask(file.close))


def wire_response(raw):
    """Return only an already signed bounded machine response."""
    return Response(raw, media_type='application/json', headers={'Cache-Control': 'no-store'})


def wire_error(error):
    """Report denial or temporary failure outside the signed receipt channel."""
    return Response(status_code=403 if isinstance(error, (ContractError, Denied, ClientDisconnect)) else 503,
                    headers={'Cache-Control': 'no-store'})
